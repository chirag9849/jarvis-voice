""""Type <words>" (jarvis.typer, design note): his words into the box he
means, locally, never the paid screen agent.

Everything here is fake: the focused element, the window's UIA boxes, the OCR lines, the
clicks, the keys and the typing (FakeWorld). Nothing touches his windows, keyboard,
clipboard or data/ files; no network, no Claude."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import agent, brain, catalog, extras, tools, typer
from jarvis.labels import Target

PRIME = "https://www.primevideo.com/region/eu/search/ref=atv_nb_sug"
WIN = (0, 0, 1920, 1080)


def edit(name="", aid="", cls="", hwnd=100, rect=(700, 40, 1200, 80), **more) -> dict:
    d = {"type": "EditControl", "name": name, "aid": aid, "cls": cls, "password": False,
         "hwnd": hwnd, "rect": rect, "ltype": "edit", "help": "", "value_ok": True,
         "readonly": False, "value": ""}
    d.update(more)
    return d


class FakeWorld:
    """The Windows side, in memory. Typing appends to the focused box's value (Ctrl+A
    first replaces it), like a real text box."""

    def __init__(self, exe="brave.exe", title="Prime Video - Brave", url=PRIME, fg=100,
                 rect=WIN, focus=None):
        self.fg = fg
        self.exes, self.titles, self.urls, self.rects = {fg: exe}, {fg: title}, {fg: url}, \
            {fg: rect}
        self.focus = dict(focus) if focus else None
        self.boxes: list[dict] = []
        self.targets: list = []
        self.after_click = None          # the focus a click gives
        self.echo = True                 # the box shows what was typed
        self.events: list = []
        self.clicks: list = []
        self.ocr_calls = 0
        self._selected = False
        self.on_type = None              # callback (a window change while typing...)
        self.classes: dict = {}
        self.apps: dict = {}             # find_window name -> hwnd
        self.app_focus: dict = {}        # hwnd -> the focus it has when it comes up
        self.front_ok = True
        self.game = False
        self.address = None              # the focus Ctrl+L gives

    def prepare(self):
        pass

    def add_window(self, hwnd, exe, title="", url="", rect=WIN, cls="", name="",
                   focus=None):
        self.exes[hwnd], self.titles[hwnd], self.urls[hwnd], self.rects[hwnd] = \
            exe, title, url, rect
        self.classes[hwnd] = cls
        if name:
            self.apps[name] = hwnd
        self.app_focus[hwnd] = focus

    def cls(self, hwnd):
        return self.classes.get(hwnd, "")

    def find_app(self, name):
        return self.apps.get(name, 0)

    def bring_up(self, hwnd):
        self.events.append(("front", hwnd))
        if not self.front_ok:
            return False
        self.fg = hwnd
        f = self.app_focus.get(hwnd)
        self.focus = dict(f, hwnd=hwnd) if f else None
        return True

    def focus_address(self, hwnd):
        self.events.append("ctrl+l")
        if self.address is not None:
            self.focus = dict(self.address, hwnd=hwnd)

    def gaming(self):
        return self.game

    def foreground(self):
        return self.fg

    def is_shell(self, hwnd):
        return False

    def same_window(self, a, b):
        return bool(a) and a == b

    def exe(self, hwnd):
        return self.exes.get(hwnd, "")

    def title(self, hwnd):
        return self.titles.get(hwnd, "")

    def url(self, hwnd):
        return self.urls.get(hwnd, "")

    def rect(self, hwnd):
        return self.rects.get(hwnd, WIN)

    def focused(self):
        return dict(self.focus) if self.focus else None

    def native_boxes(self, hwnd):
        return [dict(b) for b in self.boxes]

    def set_focus(self, b):
        self.events.append(("focus", b.get("name")))
        self.focus = {k: v for k, v in b.items() if k != "ref"}
        self.focus.update(hwnd=self.fg, value=b.get("value", ""))
        return True

    def page_targets(self, hwnd):
        self.ocr_calls += 1
        return list(self.targets)

    def click(self, x, y):
        self.clicks.append((x, y))
        self.events.append(("click", x, y))
        if self.after_click is not None:
            self.focus = dict(self.after_click)

    def select_all(self):
        self.events.append("ctrl+a")
        self._selected = True

    def type_text(self, text):
        self.events.append(("type", text))
        if self.on_type:
            self.on_type()
        if self.focus is not None and self.echo and self.focus.get("value") is not None:
            old = "" if self._selected else self.focus.get("value") or ""
            self.focus["value"] = old + text
        self._selected = False

    def enter(self):
        self.events.append("enter")

    def sleep(self, s):
        pass

    # what happened
    def typed(self):
        return [e[1] for e in self.events if isinstance(e, tuple) and e[0] == "type"]


def ocr(text, rect) -> Target:
    return Target(text, "text", "OcrText", rect, "ocr")


class Base(unittest.TestCase):
    def setUp(self):
        self.tools = SimpleNamespace(screen_allowed=True)
        self.hooks = SimpleNamespace(cancelled=lambda: False)

    def tearDown(self):
        typer.disable()

    def on(self, world, **cfg):
        cfg = dict({"focus_wait_s": 0.0, "check_s": 0.0, "settle_s": 0.0}, **cfg)
        typer.enable(cfg, hooks=self.hooks, tools=self.tools, world=world)
        return world

    def run_plan(self, args):
        return typer.plan("type_text", args).run()


# ---- the phrases --------------------------------------------------------------------------

class Phrases(Base):
    def setUp(self):
        super().setUp()
        self.on(FakeWorld())

    def test_type_requests(self):
        cases = {
            "Type Hunger Games Catching Fire.": ("Hunger Games Catching Fire", False, ""),
            "Hey Jarvis, type Hunger Games Catching Fire.": ("Hunger Games Catching Fire",
                                                             False, ""),
            "type lofi beats and search": ("lofi beats", True, "search"),
            "type lofi beats and press enter.": ("lofi beats", True, ""),
            "type hello and hit enter": ("hello", True, ""),
            "Type: \"Ocean's Eleven\"": ("Ocean's Eleven", False, ""),
            "search for Interstellar here": ("Interstellar", True, "search"),
            "search lofi in the search box": ("lofi", True, "search"),
            "write hello in the search box": ("hello", False, "search"),
            "write hello here": ("hello", False, ""),
            "enter Interstellar in the search bar": ("Interstellar", False, "search"),
            "in the search box, type Hunger Games": ("Hunger Games", False, "search"),
            "type in the search box Hunger Games": ("Hunger Games", False, "search"),
            "type lofi in the YouTube search box": ("lofi", False, "search"),
            "type hello in the text box": ("hello", False, "box"),
            "can you type Hunger Games for me please": ("Hunger Games", False, ""),
            "type rock and roll": ("rock and roll", False, ""),
            "type Code Geass": ("Code Geass", False, ""),
            "type Story of My Life": ("Story of My Life", False, ""),
            "type in Dune Part Two": ("Dune Part Two", False, ""),
            "Hunger Games type karo": ("Hunger Games", False, ""),
            "Hunger Games type karo aur search karo": ("Hunger Games", True, "search"),
            "yahan Hunger Games likho": ("Hunger Games", False, ""),
            "search box mein Hunger Games likho": ("Hunger Games", False, "search"),
            "yahan Interstellar search karo": ("Interstellar", True, "search"),
        }
        for said, (words, enter, where) in cases.items():
            self.assertEqual(typer.match(said), ("type_text", {"text": words, "enter": enter,
                                                               "where": where}), said)

    def test_not_requests_or_other_flows(self):
        for said in ("type what I say", "type what I'm saying", "type a message to Ankit",
                     "type hi to Mom on WhatsApp", "type hi in Gmail",
                     "type a reply to the email", "type an email to my boss",
                     "type lofi on YouTube", "type Hunger Games on Prime Video",
                     "type youtube.com in the address bar", "type google.com in the URL",
                     "type it", "type this out", "type here", "type in the search box",
                     "type that for me", "what type of music is this", "I'll type it later",
                     "he typed something", "write an email to my boss", "write it here",
                     "enter full screen", "search for Interstellar", "type X in the bar",
                     "type a note saying buy milk", "type faster", "typing", "type",
                     "can you type", ""):
            self.assertIsNone(typer.match(said), said)

    def test_secrets_and_public_boxes_are_requests_refused_later(self):
        self.assertEqual(typer.match("type my password")[1]["text"], "my password")
        self.assertEqual(typer.match("type nice video in the comment box")[1]["where"],
                         "public")

    def test_second_hearing_must_agree(self):
        said = "Type Hunger Games Catching Fire."
        self.assertIsNotNone(typer.match(said, "type hunger games catching fire"))
        self.assertIsNotNone(typer.match(said, "Type Hunger Game Catching Fire"))  # close
        # Other words, or no request in the second hearing: ask first (2026-11-22, the
        # 12:19 "Type hello." / "Bye, fellow." went to Claude before).
        for alt in ("Type the bunny house.", "I think it's catching fire"):
            got = typer.match(said, alt)
            self.assertEqual(got[1]["text"], "Hunger Games Catching Fire", alt)
            self.assertTrue(got[1]["check"], alt)
        got = typer.match("Type hello.", "Bye, fellow.")
        self.assertEqual(got, ("type_text", {"text": "hello", "enter": False, "where": "",
                                             "check": True}))
        # Only the second hearing asks: that one, asking first.
        got = typer.match("Bye, fellow.", "Type hello.")
        self.assertEqual(got[1]["text"], "hello")
        self.assertTrue(got[1]["check"])
        self.assertIsNone(typer.match("Bye, fellow.", "type my password"))
        self.assertIsNone(typer.match("Bye, fellow.", "Good night."))
        # A misheard Enter is no Enter: both hearings must say it.
        got = typer.match("type lofi and search", "type lofi")
        self.assertEqual(got[1]["enter"], False)
        self.assertNotIn("check", got[1])

    def test_close_hearings_through_the_router(self):
        # jarvis.extras retries with the main hearing when the two are close.
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "modules", return_value=[typer]):
            got = extras.match("Type Hunger Games.", "Tie Hunger Games.")
        self.assertEqual(got, ("type_text", {"text": "Hunger Games", "enter": False,
                                             "where": ""}))

    def test_off_matches_nothing(self):
        typer.disable()
        self.assertIsNone(typer.match("type Hunger Games"))
        self.assertIsNone(typer.asks("type Hunger Games"))

    def test_asks_after_claude(self):
        self.assertEqual(typer.asks("type Hunger Games Catching Fire")[0], "type_text")
        self.assertIsNone(typer.asks("what is the weather"))


class FromModel(Base):
    """brain.sanity_check: Claude's screen_task for "type X" (20:50) lands here."""

    GOAL = {"goal": 'Type "Hunger Games Catching Fire" into the address and search bar',
            "app": "brave"}

    def setUp(self):
        super().setUp()
        self.on(FakeWorld())

    def test_the_2050_command(self):
        self.assertEqual(typer.from_model("Type Hunger Games Catching Fire.", "screen_task",
                                          self.GOAL),
                         ("type_text", {"text": "Hunger Games Catching Fire",
                                        "enter": False, "where": ""}))

    def test_one_step_of_several_uses_his_words(self):
        got = typer.from_model("open prime video and type hunger games and search",
                               "screen_task", {"goal": 'Type "Hunger Games" in the search box'})
        self.assertEqual(got, ("type_text", {"text": "hunger games", "enter": True,
                                             "where": ""}))

    def test_words_not_his_are_never_typed(self):
        self.assertIsNone(typer.from_model("open prime video and type hunger games",
                                           "screen_task",
                                           {"goal": 'Type "Catching Fire" in the search box'}))
        self.assertIsNone(typer.from_model("open prime video", "screen_task",
                                           {"goal": 'Type "prime video" in the search box'}))

    def test_chat_messages_and_other_tools_stay(self):
        self.assertIsNone(typer.from_model("send hi to Mom on WhatsApp", "screen_task",
                                           {"goal": "send hi to Mom", "message": "hi",
                                            "to": "Mom"}))
        self.assertIsNone(typer.from_model("type Hunger Games", "spotify_play",
                                           {"query": "Hunger Games"}))
        # "type hello in Notepad" names an app: typed there (2026-11-22), no screen agent.
        self.assertEqual(typer.from_model("type hello in Notepad", "screen_task",
                                          {"goal": 'Type "hello" in Notepad'}),
                         ("type_text", {"text": "hello", "enter": True, "where": "",
                                        "app": "notepad", "auto_enter": True}))
        # One step after "open Notepad": typed into the window then in front.
        self.assertEqual(typer.from_model("open notepad and type hello", "screen_task",
                                          {"goal": 'Type "hello" in Notepad'})[1]["text"],
                         "hello")

    def test_dictate_with_words_is_typing(self):
        self.assertEqual(typer.from_model("type Hunger Games", "dictate", {})[0], "type_text")
        self.assertIsNone(typer.from_model("type what I say", "dictate", {}))

    def test_off(self):
        typer.disable()
        self.assertIsNone(typer.from_model("Type Hunger Games Catching Fire.", "screen_task",
                                           self.GOAL))

    def test_sanity_check_routes_it(self):
        got = brain.sanity_check("Type Hunger Games Catching Fire.", "screen_task",
                                 dict(self.GOAL))
        self.assertEqual(got[0], "type_text")
        self.assertEqual(got[1]["text"], "Hunger Games Catching Fire")
        typer.disable()
        # Off: as before (the evidence check drops it; the feature router then decides).
        self.assertEqual(brain.sanity_check("Type Hunger Games Catching Fire.",
                                            "screen_task", dict(self.GOAL)), ("ignore", {}))


# ---- the box he means ---------------------------------------------------------------------

class FocusedBox(Base):
    def test_focused_search_box_types_now(self):
        w = self.on(FakeWorld(focus=edit("Search Prime Video", "pv-search-nav")))
        out = self.run_plan({"text": "Hunger Games Catching Fire"})
        self.assertEqual(out, 'Typed "Hunger Games Catching Fire".')
        self.assertEqual(w.events, ["ctrl+a", ("type", "Hunger Games Catching Fire")])
        self.assertEqual(w.focus["value"], "Hunger Games Catching Fire")
        self.assertEqual(w.clicks, [])
        self.assertEqual(w.ocr_calls, 0)

    def test_old_search_text_is_replaced(self):
        w = self.on(FakeWorld(focus=edit("Search", value="old query")))
        self.run_plan({"text": "Hunger Games"})
        self.assertEqual(w.focus["value"], "Hunger Games")

    def test_enter_only_when_asked(self):
        w = self.on(FakeWorld(focus=edit("Search YouTube")))
        self.assertEqual(self.run_plan({"text": "lofi", "enter": True}),
                         'Typed "lofi" and pressed Enter.')
        self.assertEqual(w.events[-1], "enter")
        w2 = self.on(FakeWorld(focus=edit("Search YouTube")))
        self.run_plan({"text": "lofi"})
        self.assertNotIn("enter", w2.events)

    def test_end_mark_off_in_a_search_box(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        self.run_plan({"text": "what is love?"})
        self.assertEqual(w.typed(), ["what is love"])

    def test_search_box_by_kind_or_placeholder(self):
        # Chromium: an <input type=search> says "search box"; a placeholder is help text.
        for f in (edit("", ltype="search box"), edit("", help="Search movies")):
            w = self.on(FakeWorld(url="https://example.com/x", focus=f))
            self.assertTrue(self.run_plan({"text": "Dune"}).startswith("Typed"), f)
            self.assertEqual(w.typed(), ["Dune"])

    def test_unnamed_box_at_the_top_of_a_media_site_is_its_search(self):
        w = self.on(FakeWorld(focus=edit("", rect=(700, 40, 1200, 80))))
        self.assertEqual(self.run_plan({"text": "Hunger Games"}), 'Typed "Hunger Games".')
        self.assertEqual(w.typed(), ["Hunger Games"])

    def test_unnamed_box_lower_down_types_now(self):
        # 2026-11-22: any box with the cursor types at once (no "allowed, allowed").
        w = self.on(FakeWorld(focus=edit("", rect=(700, 900, 1200, 940))))
        self.assertEqual(self.run_plan({"text": "Hunger Games"}), 'Typed "Hunger Games".')
        self.assertEqual(w.typed(), ["Hunger Games"])

    def test_other_box_types_now(self):
        w = self.on(FakeWorld(exe="notepad.exe", title="Untitled - Notepad", url="",
                              focus=edit("Text editor", rect=(0, 60, 1920, 1000))))
        self.assertEqual(self.run_plan({"text": "buy milk"}), 'Typed "buy milk".')
        self.assertEqual(w.events, [("type", "buy milk")])        # no Ctrl+A outside search

    def test_other_box_with_enter(self):
        w = self.on(FakeWorld(exe="notepad.exe", title="Untitled - Notepad", url="",
                              focus=edit("Text editor")))
        self.assertEqual(self.run_plan({"text": "buy milk", "enter": True}),
                         'Typed "buy milk" and pressed Enter.')
        self.assertEqual(w.events[-1], "enter")

    def test_sign_in_page_still_asks(self):
        w = self.on(FakeWorld(url="https://accounts.google.com/signin/v2",
                              title="Sign in - Google Accounts - Brave",
                              focus=edit("Email or phone", rect=(700, 400, 1200, 440))))
        out = self.run_plan({"text": "me@example.com"})
        self.assertIsInstance(out, tools.Confirm)
        self.assertEqual(w.typed(), [])
        w.focus = edit("Something else", rect=(0, 0, 300, 30))
        self.assertEqual(out.resume(), typer.MOVED)
        w.fg = 999
        self.assertEqual(out.resume(), agent.CHANGED_MSG)
        self.assertEqual(w.typed(), [])

    def test_password_box_never(self):
        for f in (edit("Password", password=True), edit("Enter OTP"),
                  edit("Card number")):
            w = self.on(FakeWorld(url="https://example.com/login2", focus=f))
            out = self.run_plan({"text": "hunter2"})
            self.assertTrue(agent.is_refusal(out), f)
            self.assertEqual(out, typer.SECRET_BOX)
            self.assertEqual(w.typed(), [])

    def test_secret_words_never(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        out = self.run_plan({"text": "my password"})
        self.assertTrue(agent.is_refusal(out))
        self.assertEqual(w.typed(), [])

    def test_a_password_box_named_in_the_words_is_refused_by_voice(self):
        # Review 2026-11-22: the place was cut off before the secret check, so "type
        # hunter2 in the password box" went into the one clear box.
        for said in ("type hunter2 in the password box", "type 1234 in the pin box"):
            w = self.on(FakeWorld(focus=edit("Search")))
            got = typer.match(said)
            self.assertTrue(got[1].get("secret"), said)
            out = self.run_plan(got[1])
            self.assertEqual(out, typer.SECRET_WORDS_MSG, said)
            self.assertEqual(w.typed(), [], said)

    def test_public_box_typed_but_never_posted(self):
        w = self.on(FakeWorld(url="https://www.youtube.com/watch?v=abc",
                              focus=edit("Add a comment...", rect=(300, 700, 1200, 740))))
        self.assertEqual(self.run_plan({"text": "nice video"}), 'Typed "nice video".')
        out = self.run_plan({"text": " again", "enter": True, "where": "public"})
        self.assertTrue(out.endswith(typer.NO_POST))
        self.assertNotIn("enter", w.events)

    def test_payment_page_never(self):
        w = self.on(FakeWorld(url="https://www.amazon.in/checkout/pay",
                              focus=edit("Search Amazon.in")))
        out = self.run_plan({"text": "socks"})
        self.assertTrue(agent.is_refusal(out))
        self.assertEqual(w.typed(), [])

    def test_mail_boxes_type_a_draft(self):
        w = self.on(FakeWorld(url="https://mail.google.com/mail/u/0/#inbox",
                              title="Inbox - Gmail - Brave", focus=edit("Search mail")))
        self.assertEqual(self.run_plan({"text": "invoice"}), 'Typed "invoice".')
        w2 = self.on(FakeWorld(url="https://mail.google.com/mail/u/0/#inbox",
                               title="Inbox - Gmail - Brave", focus=edit("Message Body")))
        self.assertEqual(self.run_plan({"text": "see you"}), 'Typed "see you".')
        self.assertEqual(w2.typed(), ["see you"])

    def test_chat_message_box_types_and_asks_before_sending(self):
        f = edit("Type a message", rect=(600, 1000, 1800, 1040))
        w = self.on(FakeWorld(url="https://web.whatsapp.com/", title="WhatsApp - Brave",
                              focus=f))
        self.assertEqual(self.run_plan({"text": "on my way"}), 'Typed "on my way".')
        w.focus["value"] = ""
        send = self.run_plan({"text": "on my way", "enter": True})
        self.assertIsInstance(send, tools.Confirm)
        self.assertEqual(send.kind, "chat")
        self.assertIn('Send "on my way" in', send.question)
        self.assertNotIn("enter", w.events)                 # typed, not sent
        self.assertEqual(send.resume(), 'Sent "on my way".')
        self.assertEqual(w.events[-1], "enter")
        # The cursor left the box before his OK: nothing sent.
        w.events.clear()
        w.focus["value"] = ""
        send = self.run_plan({"text": "hi", "enter": True})
        w.focus = edit("Search", rect=(0, 0, 300, 30))
        self.assertEqual(send.resume(), typer.MOVED)
        self.assertNotIn("enter", w.events)

    def test_ai_prompt_box_is_like_a_search(self):
        w = self.on(FakeWorld(url="https://chatgpt.com/", title="ChatGPT - Brave",
                              focus=edit("", cls="ProseMirror", value_ok=False, value=None,
                                         rect=(600, 500, 1300, 560))))
        out = self.run_plan({"text": "draft a note to my professor?", "enter": True})
        self.assertEqual(out, 'Typed "draft a note to my professor" and pressed Enter.')
        self.assertEqual(w.events, [("type", "draft a note to my professor"), "enter"])

    def test_address_bar_with_the_cursor_is_typed_into(self):
        # 2026-11-22: he clicked it, so his words go there (its old text replaced).
        w = self.on(FakeWorld(focus=edit("Address and search bar",
                                         cls="BraveOmniboxViewViews",
                                         rect=(140, 8, 900, 44), value="primevideo.com")))
        self.assertEqual(self.run_plan({"text": "Hunger Games", "enter": True}),
                         'Typed "Hunger Games" and pressed Enter.')
        self.assertEqual(w.events, ["ctrl+a", ("type", "Hunger Games"), "enter"])
        self.assertEqual(w.ocr_calls, 0)
        # "in the search box": the page's search box, not the address bar.
        w2 = self.on(FakeWorld(focus=edit("Address and search bar",
                                          cls="BraveOmniboxViewViews",
                                          rect=(140, 8, 900, 44))))
        self.assertEqual(self.run_plan({"text": "lofi", "where": "search"}),
                         typer.NO_SEARCH)
        self.assertEqual(w2.typed(), [])

    def test_he_says_search_but_the_cursor_is_in_another_box(self):
        w = self.on(FakeWorld(exe="notepad.exe", title="Notes", url="",
                              focus=edit("Text editor")))
        self.assertEqual(self.run_plan({"text": "lofi", "where": "search", "enter": True}),
                         typer.NO_SEARCH)
        self.assertEqual(w.typed(), [])

    def test_the_typed_words_must_show(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        w.echo = False                                    # the box stays empty
        out = self.run_plan({"text": "lofi", "enter": True})
        self.assertIn("doesn't show it", out)
        self.assertNotIn("enter", w.events)

    def test_unreadable_value_still_types(self):
        w = self.on(FakeWorld(focus=edit("Search", value=None)))
        self.assertEqual(self.run_plan({"text": "lofi", "enter": True}),
                         'Typed "lofi" and pressed Enter.')

    def test_window_change_before_enter(self):
        w = self.on(FakeWorld(focus=edit("Search")))

        def away():
            w.focus = edit("Something else", rect=(0, 500, 100, 540))
        w.on_type = away
        out = self.run_plan({"text": "lofi", "enter": True})
        self.assertNotIn("enter", w.events)
        self.assertIn("didn't press Enter", out)

    def test_not_from_the_phone_or_an_unsure_wake(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        self.tools.screen_allowed = False
        self.assertEqual(self.run_plan({"text": "lofi"}), typer.AT_PC)
        self.assertEqual(w.events, [])

    def test_stop_word_before_typing(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        self.hooks.cancelled = lambda: True
        self.assertEqual(self.run_plan({"text": "lofi"}), "")
        self.assertEqual(w.events, [])

    def test_windows_refuses_the_keys(self):
        w = self.on(FakeWorld(focus=edit("Search")))

        def boom(text):
            raise RuntimeError("Windows took 0 of 8 inputs")
        w.type_text = boom
        self.assertEqual(self.run_plan({"text": "lofi"}), typer.BLOCKED_KEYS)

    def test_too_long_and_empty(self):
        self.on(FakeWorld(focus=edit("Search")))
        self.assertEqual(self.run_plan({"text": "x " * 200}), typer.TOO_LONG)
        with self.assertRaises(tools.ToolError):
            typer.plan("type_text", {"text": "  "})

    def test_off(self):
        typer.disable()
        self.assertEqual(typer.run("lofi"), typer.OFF)
        self.assertIsNone(typer.plan("timer", {}))

    def test_no_window(self):
        w = self.on(FakeWorld())
        w.fg = 0
        self.assertEqual(self.run_plan({"text": "lofi"}), typer.NO_WINDOW)


class PageSearchBox(Base):
    """Nothing editable focused in Brave: OCR finds the one search placeholder, one click,
    then the focus must be a box there before anything is typed."""

    BOX = (760, 120, 1160, 160)

    def world(self, *names, after=None, url=PRIME, title="Prime Video - Brave"):
        w = FakeWorld(url=url, title=title,
                      focus={"type": "DocumentControl", "name": "Prime Video", "hwnd": 100,
                             "rect": WIN, "value_ok": False})
        w.targets = [ocr(n, r) for n, r in names]
        w.after_click = after
        return self.on(w)

    def test_clicks_the_placeholder_then_types(self):
        w = self.world(("Home", (40, 120, 120, 160)), ("Search Prime Video", self.BOX),
                       after=edit("", rect=(700, 110, 1200, 170)))
        out = self.run_plan({"text": "Hunger Games Catching Fire"})
        self.assertEqual(out, 'Typed "Hunger Games Catching Fire".')
        self.assertEqual(w.clicks, [(960, 140)])
        self.assertEqual(w.typed(), ["Hunger Games Catching Fire"])
        self.assertLess(w.events.index(("click", 960, 140)),
                        w.events.index(("type", "Hunger Games Catching Fire")))

    def test_a_named_search_box_anywhere(self):
        w = self.world(("What do you want to play?", (700, 20, 1100, 60)),
                       url="https://open.spotify.com/", title="Spotify - Brave",
                       after=edit("What do you want to play?", rect=(690, 15, 1110, 65)))
        self.assertEqual(self.run_plan({"text": "Kesariya", "enter": True}),
                         'Typed "Kesariya" and pressed Enter.')

    def test_the_specific_placeholder_wins_over_a_menu_word(self):
        w = self.world(("Search", (1500, 20, 1580, 60)), ("Search Prime Video", self.BOX),
                       after=edit("", rect=(700, 110, 1200, 170)))
        self.run_plan({"text": "Dune"})
        self.assertEqual(w.clicks, [(960, 140)])

    def test_two_alike_is_not_clear(self):
        w = self.world(("Search", (100, 20, 180, 60)), ("Search", (1500, 20, 1580, 60)))
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.MANY)
        self.assertEqual(w.clicks, [])

    def test_none_found(self):
        w = self.world(("Home", (40, 120, 120, 160)), ("Search results for Dune", self.BOX))
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.NO_BOX)
        self.assertEqual(self.run_plan({"text": "Dune", "where": "search"}), typer.NO_SEARCH)
        self.assertEqual(w.clicks, [])

    def test_click_that_gives_no_box_types_nothing(self):
        w = self.world(("Search Prime Video", self.BOX),
                       after={"type": "ButtonControl", "name": "Search", "hwnd": 100,
                              "rect": self.BOX})
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.NOT_A_BOX)
        self.assertEqual(w.typed(), [])

    def test_click_landing_in_the_address_bar_types_nothing(self):
        w = self.world(("Search Prime Video", self.BOX),
                       after=edit("Address and search bar", cls="BraveOmniboxViewViews"))
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.NOT_A_BOX)
        self.assertEqual(w.typed(), [])

    def test_unnamed_box_elsewhere_than_the_click(self):
        w = self.world(("Search Prime Video", self.BOX),
                       after=edit("", rect=(700, 900, 1200, 940)))
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.NOT_A_BOX)
        self.assertEqual(w.typed(), [])

    def test_window_moved_before_the_click(self):
        w = self.world(("Search Prime Video", self.BOX), after=edit("Search"))
        w.page_targets = lambda h: (w.rects.__setitem__(100, (10, 10, 1900, 1070)),
                                    [ocr("Search Prime Video", self.BOX)])[1]
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.CHANGED)
        self.assertEqual(w.clicks, [])

    def test_no_clicks_in_chats_or_mail(self):
        for url, title in (("https://web.whatsapp.com/", "WhatsApp - Brave"),
                           ("https://mail.google.com/mail/u/0/", "Inbox - Gmail - Brave")):
            w = self.world(("Search or start a new chat", (40, 120, 400, 160)), url=url,
                           title=title, after=edit("Search"))
            self.assertEqual(self.run_plan({"text": "Mom"}), typer.CLICK_FIRST)
            self.assertEqual(w.clicks, [])

    def test_ocr_failure(self):
        w = self.world()

        def broken(h):
            raise RuntimeError("OCR helper didn't answer")
        w.page_targets = broken
        self.assertEqual(self.run_plan({"text": "Dune"}), typer.NO_BOX)

    def test_placeholders(self):
        ctx = typer.Ctx(100, "brave.exe", "", PRIME, "ok", "", WIN)
        names = ["Search", "Search Prime Video", "Search YouTube", "What do you want to play?",
                 "Titles, people, genres", "Ask anything", "Ask Gemini", "Movies, shows and more",
                 "Type to search", "Quick search"]
        for n in names:
            self.assertEqual(len(typer.placeholders([ocr(n, self.BOX)], ctx)), 1, n)
        for n in ("Search results for Dune", "Recent searches", "Home", "Hunger Games",
                  "Clear search history", "Searching", "Advanced search options",
                  "Search one two three four five six"):
            self.assertEqual(typer.placeholders([ocr(n, self.BOX)], ctx), [], n)


class NativeBoxes(Base):
    """Nothing editable focused in an app: its UIA boxes; exactly one, or one search box."""

    def world(self, *boxes, exe="explorer.exe", title="Downloads"):
        w = FakeWorld(exe=exe, title=title, url="",
                      focus={"type": "ListItemControl", "name": "file.txt", "hwnd": 100})
        w.boxes = [dict(b) for b in boxes]
        return self.on(w)

    def test_the_one_search_box_among_others(self):
        w = self.world(edit("Address", rect=(100, 50, 900, 80)),
                       edit("Search Downloads", rect=(1500, 50, 1900, 80)))
        self.assertEqual(self.run_plan({"text": "invoice"}), 'Typed "invoice".')
        self.assertEqual(w.events[0], ("focus", "Search Downloads"))
        self.assertEqual(w.typed(), ["invoice"])
        self.assertEqual(w.clicks, [])                     # UIA focus: no mouse

    def test_one_plain_box_is_focused_then_typed(self):
        w = self.world(edit("File name", rect=(100, 900, 900, 930)), title="Save As")
        self.assertEqual(self.run_plan({"text": "notes"}), 'Typed "notes".')
        self.assertEqual(w.events, [("focus", "File name"), ("type", "notes")])

    def test_settings_box_still_asks_and_box_gone_after_ok(self):
        w = self.world(edit("Device name", rect=(100, 900, 900, 930)),
                       exe="systemsettings.exe", title="Settings")
        out = self.run_plan({"text": "notes"})
        self.assertIsInstance(out, tools.Confirm)
        self.assertEqual(w.events, [])                     # nothing before his OK
        w.boxes = []
        self.assertEqual(out.resume(), agent.CHANGED_MSG)
        self.assertEqual(w.typed(), [])

    def test_two_plain_boxes_type_where_the_cursor_is(self):
        # Not clear which box: the keys go to the window as they are (design note:
        # "whichever active window is there ... it should type there").
        w = self.world(edit("First name", rect=(100, 100, 500, 130)),
                       edit("Last name", rect=(100, 200, 500, 230)))
        self.assertEqual(self.run_plan({"text": "Arjun"}), 'Typed "Arjun" in Explorer.')
        self.assertEqual(w.events, [("type", "Arjun")])

    def test_hidden_disabled_readonly_password_boxes_dont_count(self):
        w = self.world(edit("Search", rect=(100, 50, 500, 80), offscreen=True),
                       edit("Name", rect=(100, 100, 500, 130), enabled=False),
                       edit("Path", rect=(100, 150, 500, 180), readonly=True),
                       edit("Password", rect=(100, 200, 500, 230), password=True),
                       edit("Search apps", rect=(100, 250, 500, 280)))
        self.assertEqual(self.run_plan({"text": "paint"}), 'Typed "paint".')
        self.assertEqual(w.events[0], ("focus", "Search apps"))

    def test_combo_with_its_edit_counts_once(self):
        combo = dict(edit("Search", rect=(100, 50, 500, 80)), type="ComboBoxControl")
        inner = edit("Search", rect=(105, 52, 480, 78))
        w = self.world(combo, inner)
        self.assertEqual(self.run_plan({"text": "paint"}), 'Typed "paint".')

    def test_none_types_blind(self):
        w = self.world()
        self.assertEqual(self.run_plan({"text": "paint"}), 'Typed "paint" in Explorer.')
        self.assertEqual(self.run_plan({"text": "paint", "where": "search"}), typer.NO_SEARCH)
        self.assertEqual(w.typed(), ["paint"])

    def test_blind_with_enter_and_the_run_box(self):
        w = self.world()
        self.assertEqual(self.run_plan({"text": "paint", "enter": True}),
                         'Typed "paint" in Explorer and pressed Enter.')
        self.assertEqual(w.events[-1], "enter")
        w2 = self.world(title="Run")
        out = self.run_plan({"text": "cmd", "enter": True})
        self.assertTrue(out.endswith(typer.NO_RUN))
        self.assertNotIn("enter", w2.events)

    def test_no_blind_typing_into_players_or_games(self):
        w = self.world(exe="vlc.exe", title="VLC media player")
        self.assertEqual(self.run_plan({"text": "hello"}), typer.PLAYER)
        w2 = self.world(exe="game.exe", title="Some Game")
        w2.game = True
        self.assertEqual(self.run_plan({"text": "hello"}), typer.GAME)
        w3 = self.world(exe="notepad.exe", title="Notes")
        w3.game = True                                     # a game elsewhere: fine
        self.assertEqual(self.run_plan({"text": "hello"}), 'Typed "hello" in Notepad.')
        for w in (w, w2):
            self.assertEqual(w.typed(), [])

    def test_electron_app_skips_the_scan(self):
        # Claude's window, nothing readable focused (12:20 that day: the scan took ~5 s).
        w = self.world(exe="claude.exe", title="Claude")
        w.classes[100] = "Chrome_WidgetWin_1"
        w.native_boxes = lambda hwnd: self.fail("scanned an Electron app")
        self.assertEqual(self.run_plan({"text": "hello"}), 'Typed "hello" in Claude.')

    def test_chat_app_without_a_focused_box(self):
        w = self.world(edit("Search", rect=(0, 50, 400, 80)),
                       edit("Type a message", rect=(400, 1000, 1900, 1040)),
                       exe="whatsapp.exe", title="WhatsApp")
        out = self.run_plan({"text": "hi", "enter": True})
        self.assertEqual(w.typed(), ["hi"])                # one search box among them?
        # The search box is the one clear box: Enter there only searches.
        self.assertEqual(w.events[0], ("focus", "Search"))
        self.assertEqual(out, 'Typed "hi" and pressed Enter.')

    def test_chat_app_blind_send_asks(self):
        w = self.world(edit("Type a message", rect=(400, 1000, 1900, 1040)),
                       edit("Notes", rect=(400, 200, 1900, 240)),
                       exe="whatsapp.exe", title="WhatsApp")
        out = self.run_plan({"text": "hi", "enter": True})
        self.assertIsInstance(out, tools.Confirm)
        self.assertEqual(out.kind, "chat")
        self.assertEqual(w.typed(), ["hi"])
        self.assertNotIn("enter", w.events)
        self.assertEqual(out.resume(), 'Sent "hi".')

    def test_editable_document(self):
        doc = {"type": "DocumentControl", "name": "Text editor", "aid": "", "cls": "RichEdit",
               "rect": (0, 60, 1900, 1000), "value_ok": True, "readonly": False,
               "password": False}
        w = self.world(doc, exe="notepad.exe", title="Untitled - Notepad")
        self.assertEqual(self.run_plan({"text": "buy milk"}), 'Typed "buy milk".')


class NamedApp(Base):
    """"type X in Brave" while another app is in front (design note)."""

    def world(self):
        w = FakeWorld(exe="claude.exe", title="Claude", url="", fg=100)
        w.classes[100] = "Chrome_WidgetWin_1"
        self.on(w)
        return w

    def test_phrases(self):
        self.world()
        m = typer.match
        self.assertEqual(m("type xyz in Brave"),
                         ("type_text", {"text": "xyz", "enter": True, "where": "",
                                        "app": "brave", "auto_enter": True}))
        self.assertEqual(m("type hello world on Notepad without pressing enter"),
                         ("type_text", {"text": "hello world", "enter": False, "where": "",
                                        "app": "notepad"}))
        self.assertEqual(m("in Brave, type lofi beats")[1]["app"], "brave")
        self.assertEqual(m("Brave mein lofi type karo")[1]["text"], "lofi")
        self.assertEqual(m("type hi in WhatsApp")[1]["app"], "whatsapp")
        self.assertEqual(m("type hello in the browser and press enter")[1],
                         {"text": "hello", "enter": True, "where": "", "app": "browser"})
        self.assertEqual(m("type what is RAG in ChatGPT")[1]["app"], "chatgpt")
        self.assertIsNone(m("type hi to Mom on WhatsApp"))
        self.assertIsNone(m("type lofi on YouTube"))
        # The hearings name different apps: ask first.
        self.assertTrue(m("type xyz in Brave", "type xyz in Notepad")[1]["check"])

    def test_brings_brave_up_types_and_presses_enter(self):
        w = self.world()
        w.add_window(200, "brave.exe", "YouTube - Brave", "https://www.youtube.com/",
                     name="brave", focus=edit("Search", rect=(700, 40, 1200, 80)))
        out = self.run_plan({"text": "xyz", "app": "brave", "enter": True,
                             "auto_enter": True})
        self.assertEqual(out, 'Typed "xyz" and pressed Enter.')
        self.assertEqual(w.events[0], ("front", 200))
        self.assertEqual(w.events[-1], "enter")
        self.assertEqual(w.typed(), ["xyz"])

    def test_brave_with_no_box_uses_its_address_bar(self):
        w = self.world()
        w.add_window(200, "brave.exe", "Some page - Brave", "https://example.com/",
                     name="brave", focus={"type": "DocumentControl", "name": "page"})
        w.address = edit("Address and search bar", cls="BraveOmniboxViewViews",
                         rect=(140, 8, 900, 44))
        out = self.run_plan({"text": "xyz", "app": "brave", "enter": True,
                             "auto_enter": True})
        self.assertEqual(out, 'Typed "xyz" and pressed Enter.')
        self.assertIn("ctrl+l", w.events)
        self.assertEqual(w.events[-1], "enter")

    def test_not_open_or_wont_come_up(self):
        w = self.world()
        self.assertEqual(self.run_plan({"text": "xyz", "app": "notepad"}),
                         "Notepad isn't open.")
        w.add_window(300, "notepad.exe", "Notes", name="notepad")
        w.front_ok = False
        self.assertEqual(self.run_plan({"text": "xyz", "app": "notepad"}),
                         "I couldn't bring Notepad to the front.")
        self.assertEqual(w.typed(), [])

    def test_notepad_page_gets_no_automatic_enter(self):
        w = self.world()
        doc = {"type": "DocumentControl", "name": "Text editor", "aid": "", "cls": "RichEdit",
               "rect": (0, 60, 1900, 1000), "value_ok": True, "readonly": False,
               "password": False, "value": ""}
        w.add_window(300, "notepad.exe", "Notes", name="notepad", focus=doc)
        self.assertEqual(self.run_plan({"text": "buy milk", "app": "notepad", "enter": True,
                                        "auto_enter": True}), 'Typed "buy milk".')
        self.assertNotIn("enter", w.events)
        # He said "press enter" himself: pressed.
        self.assertEqual(self.run_plan({"text": " eggs", "app": "notepad", "enter": True}),
                         'Typed "eggs" and pressed Enter.')


class AskFirst(Base):
    def test_asks_then_types_on_yes(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        q = self.run_plan({"text": "hello", "check": True})
        self.assertIsInstance(q, tools.Question)
        self.assertEqual(q.text, 'Type "hello"?')
        self.assertEqual(w.typed(), [])
        self.assertEqual(q.on_answer("Yes."), 'Typed "hello".')
        self.assertEqual(w.typed(), ["hello"])

    def test_no_and_other_words(self):
        w = self.on(FakeWorld(focus=edit("Search")))
        w.apps["brave"] = 100
        q = self.run_plan({"text": "hello", "check": True, "app": "brave", "enter": True,
                           "auto_enter": True})
        self.assertEqual(q.text, 'Type "hello" in Brave and press Enter?')
        self.assertEqual(q.on_answer("no"), typer.NOT_TYPED)
        self.assertIsNone(q.on_answer("play Netflix"))      # a new command
        self.assertEqual(w.typed(), [])
        self.assertEqual(typer.plan("type_text", {"text": "hi", "check": True}).label,
                         "Type  ·  hi")


class LookFirst(Base):
    """2026-12-07 / 11-28: asked "Type X?", he said yes, and there was no box."""

    def ask(self, w, **args):
        self.on(w)
        out = self.run_plan(dict({"text": "Don Toliver", "check": True}, **args))
        self.assertEqual((w.events, w.clicks), ([], []))          # looking touches nothing
        return out

    def test_no_box_is_said_instead_of_asked(self):
        self.assertEqual(self.ask(FakeWorld()), typer.NO_BOX)
        self.assertEqual(self.ask(FakeWorld(exe="vlc.exe", title="VLC", url="")), typer.PLAYER)
        self.assertEqual(self.ask(FakeWorld(), where="search"), typer.NO_SEARCH)
        self.assertIn("isn't open", self.ask(FakeWorld(), app="notepad"))

    def test_a_box_on_the_page_is_asked_about_then_clicked(self):
        w = FakeWorld()
        w.targets = [ocr("Search", (700, 40, 900, 70))]
        w.after_click = edit("Search", rect=(700, 40, 1200, 80))
        q = self.ask(w)
        self.assertIsInstance(q, tools.Question)
        self.assertEqual(q.on_answer("yes"), 'Typed "Don Toliver".')
        self.assertEqual(len(w.clicks), 1)

    def test_typed_without_a_box_seen_or_in_the_address_bar_still_asks(self):
        for w, args in ((FakeWorld(exe="notepad.exe", title="Notepad", url=""), {}),
                        (FakeWorld(), {"app": "brave"})):
            w.apps["brave"] = 100
            self.assertIsInstance(self.ask(w, **args), tools.Question, args)


class Kinds(unittest.TestCase):
    def test_box_kind(self):
        k = typer.box_kind
        self.assertEqual(k(edit("Search"), "brave.exe", PRIME), "search")
        self.assertEqual(k(edit("Address and search bar", cls="OmniboxViewViews"),
                           "brave.exe"), "address")
        self.assertEqual(k(edit("Password", password=True), "brave.exe"), "secret")
        self.assertEqual(k(edit("Add a comment"), "brave.exe"), "public")
        self.assertEqual(k(edit("Type a message"), "brave.exe", "https://web.whatsapp.com/",
                           "chat"), "chat")
        self.assertEqual(k(edit("Search or start a new chat"), "brave.exe",
                           "https://web.whatsapp.com/", "chat"), "search")
        self.assertEqual(k(edit("Ask anything"), "brave.exe", "https://chatgpt.com/"), "ai")
        self.assertEqual(k(edit("Message"), "claude.exe"), "ai")
        self.assertEqual(k({"type": "ButtonControl", "name": "Search", "hwnd": 1}), "")
        self.assertEqual(k({"type": "DocumentControl", "name": "page", "hwnd": 1,
                            "value_ok": True, "readonly": False}, "brave.exe"), "")
        self.assertEqual(k(edit("Name", readonly=True)), "")

    def test_same_box(self):
        a = edit("Search", rect=(0, 0, 100, 30))
        self.assertTrue(typer.same_box(a, dict(a, rect=(5, 2, 105, 32), value="x")))
        self.assertFalse(typer.same_box(a, dict(a, name="Other")))
        self.assertFalse(typer.same_box(a, dict(a, rect=(0, 300, 100, 330))))
        self.assertFalse(typer.same_box(a, None))


class Wiring(Base):
    def test_router_and_plan(self):
        self.on(FakeWorld(focus=edit("Search")))
        with mock.patch.object(extras, "_on", True), \
                mock.patch.object(extras, "modules", return_value=[typer]):
            got = extras.match("type Hunger Games", "Type Hunger Games.")
            self.assertEqual(got[0], "type_text")
            p = extras.plan(*got)
        self.assertEqual(p.label, "Type  ·  Hunger Games")
        self.assertEqual(p.run(), 'Typed "Hunger Games".')

    def test_in_the_module_list_and_the_catalog(self):
        self.assertIn("typer", extras.MODULES)
        self.assertLess(extras.MODULES.index("typer"), extras.MODULES.index("labels"))
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.typer"], typer.ACTIONS)
        self.assertIn("type_text", catalog.all_actions())
        cards = [e for e in catalog.entries("apps") if e["action"] == "type_text"]
        self.assertTrue(cards)
        for c in typer.COMMANDS:
            for p in c["say"]:
                with mock.patch.object(typer, "_on", True):
                    self.assertEqual(typer.match(p)[0], "type_text", p)

    def test_enable_takes_only_what_extras_passes(self):
        import inspect
        params = set(inspect.signature(typer.enable).parameters)
        self.assertTrue({"hooks", "tools"} <= params)
        typer.enable({"enabled": False})
        self.assertFalse(typer.enabled())


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(Base):
    """Found by the 2026-11-22 review."""

    def test_app_after_a_box_or_enter(self):
        self.on(FakeWorld())
        got = typer.match("type hello in the search box in Brave")[1]
        self.assertEqual((got["text"], got["where"], got["app"]), ("hello", "search", "brave"))
        got = typer.match("type hello and press enter in Brave")[1]
        self.assertEqual((got["text"], got["enter"], got["app"]), ("hello", True, "brave"))
        self.assertEqual(typer.match("type hello in the comment box in Brave")[1]["where"],
                         "public")

    def test_everyday_words_are_not_apps(self):
        self.on(FakeWorld())
        self.assertEqual(typer.match("type living on the edge")[1],
                         {"text": "living on the edge", "enter": False, "where": ""})
        self.assertNotIn("app", typer.match("type I am on teams")[1])
        self.assertEqual(typer.match("type hello in Teams")[1]["app"], "teams")
        self.assertEqual(typer.match("type hello in the Edge browser")[1]["app"], "edge")

    def test_no_enter_where_it_runs_things(self):
        for exe in ("code.exe", "searchhost.exe", "powertoys.powerlauncher.exe"):
            w = self.on(FakeWorld(exe=exe, title="x", url="",
                                  focus=edit("Terminal", rect=(0, 600, 1900, 1000))))
            out = self.run_plan({"text": "del x", "enter": True})
            self.assertTrue(out.endswith(typer.NO_RUN), exe)
            self.assertNotIn("enter", w.events, exe)

    def test_the_question_says_enter(self):
        self.on(FakeWorld(focus=edit("Search"))).apps["brave"] = 100
        q = self.run_plan({"text": "hi", "check": True, "app": "brave", "enter": True,
                           "auto_enter": True})
        self.assertIn("and press Enter", q.text)


class SpokenPunctuationTest(unittest.TestCase):
    """2026-11-23 21:02 "Type, yes sir, question mark" typed the words "question mark"."""

    def test_marks_said_as_words(self):
        cases = {"yes sir, question mark": "yes sir?",
                 "hi comma how are you": "hi, how are you",
                 "will do today full stop": "will do today.",
                 "wow exclamation mark": "wow!",
                 "dear sir colon please see": "dear sir: please see",
                 "a, b comma c": "a, b, c"}
        for said, typed in cases.items():
            self.assertEqual(typer.spoken_punctuation(said), typed, said)

    def test_words_that_are_words(self):
        for t in ("what is a question mark", "the period of time", "Comma is a word",
                  "type the word comma", "add a comma here", "10:30 meeting", "question mark",
                  "pornhub.com"):
            self.assertEqual(typer.spoken_punctuation(t), t, t)


class PressEnter(Base):
    """"press Enter" on its own (design note): typer's Enter rules, no flat refusal."""

    def test_presses_in_an_ordinary_box(self):
        w = self.on(FakeWorld(focus=edit("Search Prime Video")))
        self.assertEqual(typer.press_enter(), "Pressed Enter.")
        self.assertEqual(w.events, ["enter"])
        w.events.clear()
        self.assertEqual(typer.press_enter(3), "Pressed Enter 3 times.")
        self.assertEqual(w.events, ["enter"] * 3)

    def test_no_box_focused_still_presses(self):
        w = self.on(FakeWorld(exe="notepad.exe", title="Untitled - Notepad", url=""))
        self.assertEqual(typer.press_enter(), "Pressed Enter.")
        self.assertEqual(w.events, ["enter"])

    def test_chat_box_asks_then_sends(self):
        w = self.on(FakeWorld(url="https://web.whatsapp.com/", title="WhatsApp - Brave",
                              focus=edit("Type a message", rect=(600, 1000, 1800, 1040))))
        out = typer.press_enter()
        self.assertIsInstance(out, tools.Confirm)
        self.assertEqual(out.kind, "chat")
        self.assertEqual(w.events, [])
        self.assertEqual(out.resume(), "Pressed Enter.")
        self.assertEqual(w.events, ["enter"])

    def test_window_changed_before_the_ok(self):
        w = self.on(FakeWorld(url="https://web.whatsapp.com/", title="WhatsApp - Brave",
                              focus=edit("Type a message", rect=(600, 1000, 1800, 1040))))
        out = typer.press_enter()
        w.fg = 999
        self.assertIn("window changed", out.resume())
        self.assertEqual(w.events, [])

    def test_never_posts_runs_or_pays(self):
        w = self.on(FakeWorld(url="https://www.youtube.com/watch?v=abc",
                              focus=edit("Add a comment...", rect=(300, 700, 1200, 740))))
        self.assertEqual(typer.press_enter(), typer.PUBLIC_MSG)
        w = self.on(FakeWorld(url="https://www.amazon.in/checkout/pay",
                              focus=edit("Search Amazon.in")))
        self.assertTrue(agent.is_refusal(typer.press_enter()))
        w2 = self.on(FakeWorld(exe="explorer.exe", title="Run", url=""))
        self.assertIn("I don't press Enter there", typer.press_enter())
        self.assertEqual(w.events + w2.events, [])
