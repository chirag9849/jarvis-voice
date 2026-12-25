"""jarvis.showclaude: "show Claude this" (2026-12-25). A fake world only: no screen is read, no
window moves, no key is pressed and the real clipboard is never touched."""
import contextlib
import os
import struct
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import commands, extras, overlay, showclaude, summarize, typer

SCREENS = [{"number": 1, "rect": (0, 0, 1000, 800), "primary": False, "name": "left"},
           {"number": 2, "rect": (1000, 0, 2000, 800), "primary": True, "name": "middle"},
           {"number": 3, "rect": (2000, 0, 3000, 800), "primary": False, "name": "right projector"}]

PROMPT = {"type": "EditControl", "name": "Prompt", "cls": "tiptap ProseMirror", "password": False,
          "readonly": False, "enabled": True, "offscreen": False, "rect": (100, 700, 900, 730),
          "aid": ""}


def win(exe, title, rect=(1000, 0, 2000, 760), cls="Chrome_WidgetWin_1", url="", minimised=False,
        solid=True, pid=500):
    return SimpleNamespace(exe=exe, title=title, rect=rect, cls=cls, url=url, minimised=minimised,
                           solid=solid, pid=pid)


class FakeWorld(showclaude.World):
    def __init__(self):
        self.wins = {1: win("code.exe", "error.py - Code"),
                     9: win("claude.exe", "Claude", rect=(0, 0, 1000, 800))}
        self.order = [1, 9]                   # topmost first
        self.fg = 1
        self._t = SimpleNamespace(exe=lambda h: self.wins[h].exe, cls=lambda h: self.wins[h].cls)
        self.kind, self.text, self.seq = "text", "his own words", 10
        self.picture = None
        self.game = False
        self.boxes_in = [dict(PROMPT)]
        self.focus = None
        self.done = []                        # everything that acted, in order
        self.box_clear = True
        self.box_hidden = False
        self.captured_hidden = None
        self.on_focus = self.on_settle = None
        self.secret = set()                   # windows with a password box

    def secret_box(self, h):
        return h in self.secret

    def prepare(self):
        pass

    def gaming(self):
        return self.game

    def foreground(self):
        return self.fg

    def is_shell(self, h):
        return False

    def same_window(self, a, b):
        return a == b

    def info(self, h):
        w = self.wins[h]
        return {"exe": w.exe, "title": w.title, "url": w.url, "pid": w.pid, "name": getattr(w, "name", "")}

    def windows(self):
        return list(self.order)

    def minimised(self, h):
        return self.wins[h].minimised

    def solid(self, h):
        return self.wins[h].solid

    def rect(self, h):
        return self.wins[h].rect

    def monitors(self):
        return SCREENS

    @contextlib.contextmanager
    def box_out(self):
        self.box_hidden = True
        try:
            yield self.box_clear
        finally:
            self.box_hidden = False

    def capture(self, rect):
        self.captured_hidden = self.box_hidden
        self.done.append(("capture", tuple(rect)))
        if getattr(self, "on_capture", None):
            self.on_capture()
        return np.zeros((4, 4, 3), np.uint8)

    def clip_kind(self):
        return self.kind

    def clip_text(self):
        return self.text

    def set_text(self, text):
        self.done.append(("text back", text))
        self.seq += 1
        return True

    def set_picture(self, img):
        self.picture = img
        self.seq += 1
        self.done.append(("picture",))
        return True

    def clip_seq(self):
        return self.seq

    def bring_up(self, h):
        self.done.append(("up", h))
        self.fg = h
        return True

    def focused(self):
        return dict(self.focus) if self.focus else None

    def boxes(self, h):
        return [dict(b) for b in self.boxes_in]

    def set_focus(self, box):
        self.done.append(("focus", box["name"]))
        self.focus = dict(box, hwnd=self.fg)
        if self.on_focus:
            self.on_focus()
        return True

    def paste(self):
        self.done.append(("paste", self.fg))

    def sleep(self, s):
        if self.on_settle:
            f, self.on_settle = self.on_settle, None
            f()

    def did(self, what):
        return [d for d in self.done if d[0] == what]


class Base(unittest.TestCase):
    def setUp(self):
        self.w = FakeWorld()
        self.cancel = threading.Event()
        self.tools = SimpleNamespace(screen_allowed=True)
        patches = [mock.patch.object(showclaude, "WORLD", self.w),
                   mock.patch.dict(os.environ)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        showclaude.enable({"focus_wait_s": 0.0}, hooks=SimpleNamespace(cancelled=self.cancel.is_set),
                          tools=self.tools)
        self.addCleanup(showclaude.disable)

    def say(self, text):
        got = showclaude.match(text)
        self.assertIsNotNone(got, text)
        return showclaude.plan(*got).run()

    def assert_untouched(self):
        self.assertEqual([d for d in self.w.done if d[0] != "capture"], [])
        self.assertIsNone(self.w.picture)


class Words(Base):
    WINDOW = ["show Claude this", "Show Claude this.", "Hey Jarvis, show Claude this window",
              "show cloud this", "show this to Claude", "send this to Claude",
              "paste a screenshot into Claude", "send it to Claude", "send this error to Claude",
              "send Claude a screenshot", "send a screenshot to Claude",
              "put a screenshot of this in Claude", "can you show Claude this page please",
              "give this screenshot to the Claude app", "ye Claude ko dikhao", "Claude ko ye dikha do",
              "isko Claude ko bhejo"]
    SCREEN = ["show Claude my screen", "send this screen to Claude", "show Claude the screen",
              "show Claude what's on my screen", "send a screenshot of my screen to Claude",
              "Claude ko screen dikhao", "show my screen to Claude"]
    NOT = ["show Claude", "show this", "open Claude", "show me Claude", "ask Claude about this",
           "send this to Mom", "send this to the cloud", "put this in the cloud",
           "show Claude this and fix it", "I will show Claude this later",
           "did you show Claude this", "show Claude the money", "type this in Claude",
           "send this message to Claude and press enter", "take a screenshot",
           "copy this", "paste this", "paste this into Claude", "copy this to Claude", "put it in Claude", "show Claude this is how it's done",
           "close Claude", "move Claude to screen 2", "share my screen", "show the cloud"]

    def test_window(self):
        for t in self.WINDOW:
            self.assertEqual(showclaude.match(t), ("show_claude", {"what": "window", "screen": ""}), t)

    def test_screen(self):
        for t in self.SCREEN:
            self.assertEqual(showclaude.match(t), ("show_claude", {"what": "screen", "screen": "front"}), t)
        self.assertEqual(showclaude.match("show Claude screen 3")[1]["screen"], "3")
        self.assertEqual(showclaude.match("send the second screen to Claude")[1]["screen"], "2")

    def test_not_requests(self):
        for t in self.NOT:
            self.assertIsNone(showclaude.match(t), t)

    def test_second_hearing(self):
        self.assertIsNone(showclaude.match("show Claude this", "and that's the weather today"))
        self.assertIsNotNone(showclaude.match("show Claude this", "show clot this"))

    def test_no_one_before_us_takes_the_words(self):
        for t in self.WINDOW + self.SCREEN:
            self.assertIsNone(commands.match(t, "model"), t)
            self.assertIsNone(typer._decide(t), t)

    def test_off_until_enabled_and_wired(self):
        showclaude.disable()
        self.assertIsNone(showclaude.match("show Claude this"))
        self.assertIn("showclaude", extras.MODULES)


class Run(Base):
    def test_window_into_claude_and_his_copy_back(self):
        out = self.say("show Claude this")
        self.assertEqual(out, showclaude.PASTED.format(what="the window"))
        self.assertEqual(self.w.done, [("capture", (1000, 0, 2000, 760)), ("picture",), ("up", 9),
                                       ("focus", "Prompt"), ("paste", 9),
                                       ("text back", "his own words")])
        self.assertTrue(self.w.captured_hidden)          # Jarvis's own box out of it

    def test_the_cursor_already_in_the_box(self):
        self.w.focus = dict(PROMPT, hwnd=9)
        self.say("show Claude this")
        self.assertEqual(self.w.did("focus"), [])
        self.assertEqual(self.w.did("paste"), [("paste", 9)])

    def test_screens(self):
        self.assertIn("screen 2", self.say("show Claude my screen"))
        self.assertEqual(self.w.did("capture"), [("capture", (1000, 0, 2000, 800))])
        self.w.done.clear()
        self.w.fg = 1
        self.assertIn("screen 3", self.say("show Claude screen 3"))
        self.assertEqual(self.w.did("capture"), [("capture", (2000, 0, 3000, 800))])
        self.assertIn("1 to 3", self.say("show Claude screen 4"))

    def test_claude_in_front(self):
        self.w.fg = 9
        self.assertEqual(self.say("show Claude this"), showclaude.IS_CLAUDE)
        self.assertEqual(self.w.done, [])
        self.assertIn("screen 1", self.say("show Claude my screen"))   # a screen is fine

    def test_an_old_console_running_claude_code_is_not_the_app(self):
        self.w.wins[1] = win("claude.exe", "claude", cls="ConsoleWindowClass")
        self.assertIn("the window", self.say("show Claude this"))
        self.assertEqual(self.w.did("up"), [("up", 9)])

    def test_password_manager(self):
        self.w.wins[1] = win("bitwarden.exe", "Bitwarden")
        out = self.say("show Claude this")
        self.assertEqual(out, showclaude.PASSWORDS)
        self.assertTrue(out.restricted)
        self.assertEqual(self.w.done, [])

    def test_private_pages_and_chats(self):
        for bad in (win("brave.exe", "Inbox", url="mail.google.com/mail/u/0"),
                    win("brave.exe", "Accounts", url="netbanking.example.com/login"),
                    win("brave.exe", "Checkout - Shop - Brave"),
                    win("brave.exe", "(1) WhatsApp - Brave"),
                    win("whatsapp.root.exe", "WhatsApp")):
            self.w.wins[1] = bad
            self.assertEqual(self.say("show Claude this"), showclaude.PRIVATE, bad.title)
        self.assertEqual(self.w.done, [])

    def test_a_terminal_or_an_ordinary_page_is_fine(self):
        for ok in (win("windowsterminal.exe", "npm test"),
                   win("brave.exe", "Build failed - Brave", url="github.com/a/b/actions")):
            self.w.wins[1], self.w.fg = ok, 1
            self.assertIn("Pasted", self.say("show Claude this"), ok.title)

    def test_what_shows_on_a_screen(self):
        self.w.wins[5] = win("bitwarden.exe", "Bitwarden")
        self.w.order = [1, 5, 9]                        # behind a window that fills it
        self.assertIn("Pasted", self.say("show Claude my screen"))
        self.w.done.clear()
        self.w.fg = 1
        self.w.order = [5, 1, 9]                        # on top
        self.assertEqual(self.say("show Claude my screen"), showclaude.PASSWORDS)
        self.w.order = [1, 5, 9]
        self.w.wins[1] = win("code.exe", "a", rect=(1000, 0, 1500, 800))     # half of it
        self.assertEqual(self.say("show Claude my screen"), showclaude.PASSWORDS)
        self.w.wins[1] = win("x.exe", "overlay", solid=False)                # sees through
        self.assertEqual(self.say("show Claude my screen"), showclaude.PASSWORDS)
        self.w.wins[5] = win("bitwarden.exe", "Bitwarden", minimised=True)
        self.assertIn("Pasted", self.say("show Claude my screen"))

    def test_something_private_over_the_front_window(self):
        self.w.wins[5] = win("whatsapp.exe", "WhatsApp", rect=(1800, 500, 2000, 700))
        self.w.order = [5, 1, 9]
        self.assertEqual(self.say("show Claude this"), showclaude.PRIVATE)
        self.w.order = [1, 5, 9]                        # under it: not in the picture
        self.assertIn("Pasted", self.say("show Claude this"))

    def test_control_modes_picture_rule(self):
        from jarvis import eyes
        with eyes.guarded(lambda *a: "Not that one."):
            self.assertEqual(self.say("show Claude this"), "Not that one.")
        self.assertEqual(self.w.done, [])

    def test_a_game(self):
        self.w.game = True
        self.assertEqual(self.say("show Claude this"), showclaude.GAME)
        self.assertEqual(self.w.done, [])

    def test_not_from_his_phone_or_after_an_unsure_wake(self):
        self.tools.screen_allowed = False
        self.assertEqual(self.say("show Claude this"), showclaude.AT_PC)
        self.assertEqual(self.w.done, [])

    def test_jarvis_in_front(self):
        self.w.wins[1] = win("python.exe", "tk", pid=os.getpid())
        self.assertEqual(self.say("show Claude this"), showclaude.NO_WINDOW)
        self.assert_untouched()

    def test_no_picture_while_the_box_is_in_the_way(self):
        self.w.box_clear = False
        self.assertIn("my own box", self.say("show Claude this"))
        self.assertEqual(self.w.done, [])

    def test_no_claude_app(self):
        del self.w.wins[9]
        self.w.order = [1]
        out = self.say("show Claude this")
        self.assertEqual(out, showclaude.NOT_OPEN + showclaude.ON_CLIPBOARD)
        self.assertEqual(self.w.did("paste") + self.w.did("text back"), [])
        self.assertIsNotNone(self.w.picture)

    def test_no_message_box(self):
        for boxes in ([], [dict(PROMPT), dict(PROMPT)],
                      [dict(PROMPT, name="Search", cls="input")],
                      [dict(PROMPT, name="Title")],                    # some other editor
                      [dict(PROMPT, readonly=True)]):
            self.w.boxes_in, self.w.focus, self.w.fg = boxes, None, 1
            self.assertEqual(self.say("show Claude this"),
                             showclaude.NO_BOX + showclaude.ON_CLIPBOARD, boxes)
        self.assertEqual(self.w.did("paste"), [])

    def test_a_box_that_shows_on_the_second_look(self):
        looks = []

        def boxes(h):
            looks.append(h)
            return [dict(PROMPT)] if len(looks) > 1 else []
        self.w.boxes = boxes
        self.assertIn("Pasted", self.say("show Claude this"))

    def test_never_into_another_app(self):
        def away():
            self.w.fg = 1                       # another window came to the front
        self.w.on_focus = away
        out = self.say("show Claude this")
        self.assertEqual(out, showclaude.CHANGED + showclaude.ON_CLIPBOARD)
        self.assertEqual(self.w.did("paste"), [])

    def test_cursor_moved_just_before_the_paste(self):
        seen = []
        real = self.w.focused

        def moving():
            seen.append(1)
            f = real()
            if f and len(seen) > 2:             # after the box was found
                f["name"], f["cls"] = "Search", "input"
            return f
        self.w.focused = moving
        self.assertEqual(self.say("show Claude this"), showclaude.CHANGED + showclaude.ON_CLIPBOARD)
        self.assertEqual(self.w.did("paste"), [])

    def test_something_else_copied_meanwhile(self):
        def copy():
            self.w.seq += 1
        self.w.on_settle = copy
        self.assertEqual(self.say("show Claude this"), showclaude.OTHER_COPY)
        self.assertEqual(self.w.did("paste") + self.w.did("text back"), [])

    def test_a_copy_after_the_paste_is_left_alone(self):
        real = self.w.paste

        def paste():
            real()
            self.w.on_settle = lambda: setattr(self.w, "seq", self.w.seq + 1)
        self.w.paste = paste
        self.assertEqual(self.say("show Claude this"), showclaude.PASTED.format(what="the window"))
        self.assertEqual(self.w.did("text back"), [])

    def test_what_cannot_be_put_back_is_said(self):
        for kind, note in (("other", showclaude.NOT_BACK), ("private", showclaude.NOT_BACK_PRIVATE),
                           ("empty", "")):
            self.w.kind, self.w.fg, self.w.focus = kind, 1, None
            self.assertEqual(self.say("show Claude this"),
                             showclaude.PASTED.format(what="the window") + note, kind)
        self.assertEqual(self.w.did("text back"), [])

    def test_terminate_before_the_picture(self):
        self.cancel.set()
        self.assertEqual(self.say("show Claude this"), "")
        self.assertEqual(self.w.done, [])

    def test_terminate_before_the_paste(self):
        self.w.on_settle = self.cancel.set
        self.assertEqual(self.say("show Claude this"), "")
        self.assertEqual(self.w.did("paste"), [])
        self.assertEqual(self.w.did("text back"), [("text back", "his own words")])


class WhatIsThis(Base):
    """"What is this?" (2026-12-25): one picture of the window in front, a short answer in the box."""
    YES = ["what is this", "What's this?", "Hey Jarvis, what is this", "what is this window", "what's this error",
           "what is this app", "what am I looking at", "what does this error mean", "tell me what this is",
           "explain this error", "ye kya hai", "yeh kya hai", "ye error kya hai", "what does this mean",
           "ye kya likha hai", "yeh kya likha hai"]
    NOT = ["what is that", "what's this song", "what is this song called", "what's this video about", "what is this page about",
           "what is this message", "what does this message say", "what is this mail", "what is this about", "what is this guy saying",
           "what is this nonsense", "what's on", "what's the time", "what is this going to cost", "ye kya hai yaar tu bol",
           "ye gaana kya hai", "what is this and that", "I don't know what this is", "what was this"]

    def setUp(self):
        super().setUp()
        self.asked = []
        self.answer = "A build error in VS Code.\nA bracket is missing on line 4."

        def ask(task, sources, image=None):
            self.asked.append((task, sources, image))
            return self.answer
        p = mock.patch.object(summarize, "ask_claude", ask)
        p.start()
        self.addCleanup(p.stop)

    def test_words(self):
        for t in self.YES:
            self.assertEqual(showclaude.match(t), ("what_is_this", {}), t)
            self.assertIsNone(commands.match(t, "model"), t)
            self.assertIsNone(typer._decide(t), t)
        for t in self.NOT:
            self.assertIsNone(showclaude.match(t), t)

    def test_both_hearings_and_never_after_claude_said_no(self):
        # False, not None: extras would try one hearing alone when the two sound alike.
        extras._on, was = True, extras._on
        self.addCleanup(setattr, extras, "_on", was)
        for other in ("what is this going to cost me", "what is this song", "what is this nonsense", "what is this place"):
            for a, b in (("what is this", other), (other, "what is this")):
                self.assertIs(showclaude.match(a, b), False, (a, b))
                with mock.patch.object(extras, "modules", lambda names=None: [showclaude]):
                    self.assertIsNone(extras.match(a, b), (a, b))
        self.assertIsNotNone(showclaude.match("what is this", "What's this?"))
        self.assertIsNone(showclaude.asks("what is this"))
        self.assertIsNotNone(showclaude.asks("show Claude this"))

    def test_one_picture_and_the_answer_for_the_box_only(self):
        out = self.say("what is this")
        self.assertEqual(out.box, self.answer)
        self.assertNotIn("bracket", str(out))              # logs, Claude and Telegram
        self.assertEqual(self.w.done, [("capture", (1000, 0, 2000, 760))])
        self.assertTrue(self.w.captured_hidden)
        (task, sources, image), = self.asked
        self.assertEqual((task, sources, image[:4]), ("look", [], b"\x89PNG"))

    def test_not_chats_mail_bank_or_passwords(self):
        for bad in (win("whatsapp.root.exe", "WhatsApp"), win("olk.exe", "Inbox - Outlook"),
                    win("brave.exe", "Inbox", url="mail.google.com/mail/u/0"),
                    win("brave.exe", "Accounts", url="netbanking.example.com/login"),
                    win("bitwarden.exe", "Bitwarden")):
            self.w.wins[1] = bad
            self.assertTrue(self.say("what is this").restricted, bad.title)
        self.w.wins[1] = win("code.exe", "a")
        self.w.wins[5] = win("whatsapp.exe", "WhatsApp", rect=(1800, 500, 2000, 700))
        self.w.order = [5, 1, 9]                        # over the window in front
        self.assertTrue(self.say("what is this").restricted)
        self.assertEqual((self.w.done, self.asked), ([], []))

    def test_what_control_mode_keeps_out_of_pictures(self):
        web = lambda title, url="example.com/x": win("brave.exe", title, url=url)
        for bad in (web("Search - Brave (Private)"), win("msedge.exe", "News - [InPrivate] - Microsoft Edge", url="example.com/x"),
                    web("Example - Brave", "example.com/oauth/authorize"), web("Welcome - Brave", ""),
                    web("Enter OTP - Example - Brave", "example.com/verify"), web("Verify OTP - Brave"),
                    web("Dashboard - Brave", "dhan.co/portfolio"), web("Dashboard - Brave", "indmoney.com/home"),
                    win("lastpass.exe", "Vault"), win("nordpass.exe", "NordPass"), win("proton pass.exe", "Proton Pass"),
                    win("enpass.exe", "Enpass"), win("phoneexperiencehost.exe", "Phone Link"), win("hdfcbank.exe", "HDFC Bank"),
                    win("steam.exe", "Sign in to Steam"), win("", "Something"), win("chromium.exe", "News (Incognito)"),
                    win("arc.exe", "News"), win("zen.exe", "News"), win("comet.exe", "News"), win("protonpass.exe", "Vault"),
                    win("keeperpasswordmanager.exe", "Keeper"), win("roboform.exe", "RoboForm"), win("keeweb.exe", "KeeWeb")):
            self.w.wins[1] = bad
            self.assertTrue(self.say("what is this").restricted, bad.title)
        self.w.wins[1] = win("notepad.exe", "a.txt - Notepad")
        self.w.secret = {1}
        self.assertEqual(self.say("what is this"), showclaude.PRIVATE_LOOK)
        self.assertEqual((self.w.done, self.asked), ([], []))
        self.w.secret = set()
        self.w.wins[1] = web("News - Example - Brave", "example.com/news")
        self.assertEqual(self.say("what is this").box, self.answer)

    def test_a_video_in_full_screen_hides_its_address(self):
        def front(title, name, url=""):
            self.w.wins[1] = win("brave.exe", title, url=url)
            self.w.wins[1].name = name
            return self.say("what is this")
        film = "How bread is made - YouTube - Brave"
        self.assertEqual(front(film, film).box, self.answer)
        for title, name in ((film, None), (film, ""), (film, film + " (Incognito)"), ("Welcome - Brave", "Welcome - Brave"),
                            ("Enter OTP - YouTube - Brave", "Enter OTP - YouTube - Brave")):
            self.assertTrue(front(title, name).restricted, (title, name))
        self.assertEqual(len(self.asked), 1)

    def test_a_window_that_comes_up_during_the_picture(self):
        self.w.wins[5] = win("bitwarden.exe", "Bitwarden", rect=(1800, 500, 2000, 700))
        self.w.on_capture = lambda: self.w.order.insert(0, 5)
        self.assertTrue(self.say("what is this").restricted)
        self.w.order.remove(5)
        self.w.on_capture = lambda: setattr(self.w, "fg", 9)
        self.assertEqual(self.say("what is this"), showclaude.MOVED)
        self.assertEqual(self.asked, [])

    def test_when_not(self):
        self.tools.screen_allowed = False
        self.assertEqual(self.say("what is this"), showclaude.AT_PC)
        self.tools.screen_allowed = True
        self.w.fg = 0
        self.assertEqual(self.say("what is this"), showclaude.NOTHING_IN_FRONT)
        self.w.fg = 1
        self.w.box_clear = False
        self.assertIn("my own box", self.say("what is this"))
        self.cancel.set()
        self.assertEqual(self.say("what is this"), "")
        self.assertEqual((self.w.done, self.asked), ([], []))

    def test_claude_is_down(self):
        with mock.patch.object(summarize, "ask_claude", side_effect=summarize.ClaudeDown(summarize.PAUSED)):
            self.assertIn("paused", self.say("what is this"))


class Pieces(unittest.TestCase):
    def test_dib_is_bottom_up_bgr_with_padded_rows(self):
        img = np.zeros((2, 3, 3), np.uint8)
        img[0, 0] = (1, 2, 3)                       # top left, RGB
        img[1, 2] = (7, 8, 9)                       # bottom right
        data = showclaude.dib(img)
        size, w, h, planes, bits = struct.unpack("<IiiHH", data[:16])
        self.assertEqual((size, w, h, planes, bits), (40, 3, 2, 1, 24))
        rows = data[40:]
        self.assertEqual(len(rows), 2 * 12)          # 9 bytes a row, to 12
        self.assertEqual(tuple(rows[6:9]), (9, 8, 7))        # first row stored = the bottom
        self.assertEqual(tuple(rows[12:15]), (3, 2, 1))

    def test_the_box_leaves_the_captures_and_comes_back(self):
        calls, affinity = [], []
        dots = SimpleNamespace(spots=[(22,)], world=SimpleNamespace(
            capture=lambda h, x: calls.append(("dot", h, x))))
        box = SimpleNamespace(_dots=dots, _hwnd=lambda: 11, _live=False, _capture_set=False,
                              _capture_mode=lambda: calls.append("mode"),
                              call=lambda fn: fn(None))
        with mock.patch.object(overlay.user32, "SetWindowDisplayAffinity",
                               lambda h, v: affinity.append((h.value, v)) or 1):
            self.assertTrue(overlay.Overlay.out_of_pictures(box, True).is_set())
        self.assertEqual(affinity, [(11, 0x11), (22, 0x11)])
        self.assertIsNone(box._capture_set)
        self.assertTrue(box._kept_out)
        # The box appearing meanwhile (a call is on) doesn't put it back into captures.
        with mock.patch.object(overlay.user32, "SetWindowDisplayAffinity",
                               lambda h, v: affinity.append((h.value, v)) or 1):
            overlay.Overlay._capture_mode(box)
        self.assertEqual(len(affinity), 2)
        self.assertTrue(overlay.Overlay.out_of_pictures(box, False).is_set())
        self.assertFalse(box._kept_out)
        self.assertEqual(calls, ["mode", ("dot", 22, False)])


if __name__ == "__main__":
    unittest.main()
