"""jarvis.snippets: "save this as my intro", "insert my intro" (2026-12-25). A fake window, a fake
clipboard and a file in temp: no key is pressed and his own clipboard is never touched."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import catalog, control_gate, extras, selected, snippets, stage, typer

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from test_selected import FakeWorld  # noqa: E402

INTRO = "Hi, I'm Asha. I build small tools."
LONG = "Hi,\nI'm Asha.\n\nBest regards"


class Keys:
    """jarvis.typer's side of the same fake window."""

    def __init__(self, w):
        self.w = w

    def __getattr__(self, name):                 # foreground, is_shell, same_window, focused, gaming, sleep
        return getattr(self.w, name)

    def exe(self, h):
        return self.w.exe

    def title(self, h):
        return self.w.title

    def url(self, h):
        return self.w.url

    def rect(self, h):
        return 0, 0, 1000, 800

    def type_text(self, text):
        assert "\n" not in text and "\t" not in text, "a line break as a key sends or leaves the box"
        self.w.done.append(("typed", text))
        self.w.value += text

    def enter(self):
        raise AssertionError("Enter was pressed")


class World(FakeWorld):
    def __init__(self):
        super().__init__()
        self._t = Keys(self)

    @property
    def t(self):
        return self._t

    def paste(self):
        self.done.append(("paste", self.clip))
        self.value += self.clip


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "snippets.json"
        self.w, self.cancel = World(), threading.Event()
        self.tools, self.app = SimpleNamespace(screen_allowed=True), SimpleNamespace(_last_cmd=None)
        self.hooks = SimpleNamespace(cancelled=self.cancel.is_set, app=self.app)
        for p in (mock.patch.object(selected, "WORLD", self.w), mock.patch.object(snippets, "FILE", self.file)):
            p.start()
            self.addCleanup(p.stop)
        selected.enable({"copy_wait_s": 0.0, "restore_s": 0.0})
        self.addCleanup(selected.disable)
        snippets.enable({}, hooks=self.hooks, tools=self.tools)
        self.addCleanup(snippets.stop)
        stage.enable({}, hooks=self.hooks)
        self.addCleanup(stage.stop)

    def say(self, text):
        got = snippets.match(text)
        self.assertTrue(got, text)
        return snippets.plan(*got).run()

    def have(self, **texts):
        self.file.write_text(json.dumps({"snippets": texts, "aside": []}), encoding="utf-8")

    def saved(self):
        return json.loads(self.file.read_text(encoding="utf-8"))["snippets"] if self.file.exists() else {}

    def acted(self):
        return [d for d in self.w.done if d[0] in ("typed", "paste")]


class Words(Base):
    def test_save(self):
        for t, name, source in (
                ("save this as my intro", "intro", ""), ("Hey Jarvis, save this as my intro.", "intro", ""),
                ("save this text as my office address", "office address", ""),
                ("save this as a snippet called sign off", "sign off", ""),
                ("save what I copied as my intro", "intro", "copied"), ("save the clipboard as my intro", "intro", "copied"),
                ("save the selected text as my intro", "intro", "marked"), ("isko mera intro save karo", "intro", "")):
            self.assertEqual(snippets.match(t), ("snippet", {"do": "save", "name": name, "from": source}), t)

    def test_not_ours(self):
        self.have(intro=INTRO)
        for t in ("save this as my wallpaper", "save this as my default folder", "save this as a pdf", "save this",
                  "save it as my intro", "save this as my intro and send it", "insert my photo", "insert a row",
                  "insert my intro and press enter", "type my name", "paste it here", "forget my Netflix password",
                  "forget that rule", "forget my address", "my intro", "play my intro", "I will insert my intro",
                  "bring back my tabs", "bring back my intro"):
            self.assertIsNone(snippets.match(t), t)

    def test_known_names_only(self):
        self.assertIsNone(snippets.match("insert my intro"))
        self.have(intro=INTRO, address="12 Hill Road")
        for t in ("insert my intro", "paste my intro here", "put my intro in here", "type my intro", "insert the intro snippet",
                  "insert snippet intro", "mera intro daal do", "mera intro yahan paste karo"):
            self.assertEqual(snippets.match(t), ("snippet", {"do": "insert", "name": "intro"}), t)
        self.assertEqual(snippets.match("forget my intro")[1], {"do": "forget", "name": "intro"})
        for t in ("what snippets do I have", "which snippets are saved", "show my snippets"):
            self.assertEqual(snippets.match(t)[1], {"do": "list"}, t)

    def test_two_hearings(self):
        self.have(intro=INTRO, address="12 Hill Road")
        self.assertIs(snippets.match("insert my intro", "insert my address"), False)
        self.assertIs(snippets.match("forget my intro", "insert my intro"), False)
        self.assertIsNone(snippets.match("insert my intro", "play some music"))
        self.assertIsNone(snippets.match("insert my intro", "insert my intros"))      # extras: close hearings
        with mock.patch.object(extras, "_on", True):
            self.assertEqual(extras.match("insert my intro", "insert my intros")[1], {"do": "insert", "name": "intro"})

    def test_exact_names_only(self):
        self.have(**{"address 2": "12 Hill Road", "number": "98765 43210"})
        for t in ("insert my address 1", "insert my address", "add the numbers", "insert my numbers"):
            self.assertIsNone(snippets.match(t), t)
        for pair in (("insert my address 1", "insert my address 2"), ("insert my address 2", "insert my address one")):
            self.assertIs(snippets.match(*pair), False, pair)
        self.assertIn("no snippet called address 1", self.say("insert snippet address 1"))
        self.assertEqual(self.acted(), [])

    def test_a_resume_or_version_is_a_file(self):
        for t in ("resume", "cv", "assignment", "final version"):
            self.assertIsNone(snippets.match(f"save this as my {t}"), t)
        self.assertTrue(snippets.match("save this as a snippet called resume"))

    def test_routing(self):
        self.have(intro=INTRO)
        typer.enable({}, world=self.w.t)
        self.addCleanup(typer.disable)
        with mock.patch.object(extras, "_on", True):
            for t in ("save this as my intro", "insert my intro", "type my intro", "what snippets do I have", "forget my intro"):
                self.assertEqual((extras.match(t, None) or ("",))[0], "snippet", t)
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.snippets"], snippets.ACTIONS)
        self.assertIsNone(control_gate.tool("snippet", {"do": "insert"}, feature=True))


class Save(Base):
    def test_marked_text_and_his_copy_comes_back(self):
        self.w.sel, self.w.value = INTRO, INTRO
        out = self.say("save this as my intro")
        self.assertEqual(self.saved(), {"intro": INTRO})
        self.assertEqual(self.w.clip, "his own copy")
        self.assertIn("from what you marked", out)
        self.assertIn("Asha", out.box)
        self.assertNotIn("Asha", str(out))               # what the log gets

    def test_nothing_marked_takes_the_copy(self):
        self.w.sel, self.w.clip = "", LONG.replace("\n", "\r\n")
        self.assertIn("from what you copied", self.say("save this as my intro"))
        self.assertEqual(self.saved(), {"intro": LONG})

    def test_copied_when_he_says_so(self):
        self.w.clip = INTRO
        self.say("save what I copied as my intro")
        self.assertEqual((self.saved(), self.w.done), ({"intro": INTRO}, []))

    def test_marked_when_he_says_so(self):
        self.w.sel = ""
        self.assertIn("Nothing is selected", self.say("save the selected text as my intro"))
        self.assertEqual(self.saved(), {})

    def test_no_key_in_a_terminal_or_password_box(self):
        for change in ({"exe": "windowsterminal.exe"}, {"box": dict(self.w.box, password=True)}):
            with self.subTest(change), mock.patch.multiple(self.w, **change):
                self.assertIn("from what you copied", self.say("save this as my intro"))
                self.assertNotIn(("copy",), self.w.done)

    def test_private_copy_or_picture(self):
        self.w.sel = ""
        for kind in ("private", "other", "empty"):
            self.w.kind = kind
            self.assertEqual(self.say("save this as my intro"), snippets.NOTHING, kind)
        self.assertEqual(self.saved(), {})

    def test_secrets(self):
        self.w.sel = ""
        for t in ("Tr0ub4dor&3", "my password is Tr0ub4dor&3", "4111 1111 1111 1111", "482913", "2345 6789 0123", "ABCDE1234F",
                  # put together here, so that no scan takes this file for a leak
                  "sk-" + "ant-api03-" + "Ab1" * 10, "gh" + "p_" + "a1B2" * 9, "my key: " + "9f86d081" * 4,
                  "asha@okbank", "Passport M1234567", "-----BEGIN RSA " + "PRIVATE KEY-----\nabc"):
            self.w.clip = t
            self.assertEqual(self.say("save this as my intro"), snippets.SECRET, t)
        self.w.clip = INTRO
        self.assertEqual(self.say("save this as my wifi password") if snippets.match("save this as my wifi password")
                         else snippets.SECRET, snippets.SECRET)
        self.assertEqual(self.saved(), {})

    def test_a_login_by_name(self):
        self.w.sel, self.w.clip = "", INTRO
        for name in ("netflix login", "wifi password", "bank pin", "house key", "last otp", "cvv", "debit card"):
            self.assertEqual(self.say(f"save this as my {name}"), snippets.SECRET, name)
        self.assertEqual(self.saved(), {})

    def test_a_password_among_other_words(self):
        self.w.sel = ""
        for t in ("asha\nKx9!mQ2z", "asha Kx9!mQ2z", "asha\r\nKx9mQ2z", "Use this for the site Kx9!mQ2z and then go on",
                  "asha\nhunter2", "asha hunter22", "asha\n482913", "user: asha\npass: sunshine", "asha / Kx9-mQ2z"):
            self.w.clip = t
            self.assertEqual(self.say("save this as my intro"), snippets.SECRET, t)
        self.assertEqual(self.saved(), {})

    def test_ordinary_texts_are_no_secret(self):
        for t in (INTRO, LONG, "rohan@example.com", "+91 98765 43210", "Call me on 98765 43210 after 6 pm.",
                  "12 Hill Road, Pune 411001", "https://www.linkedin.com/in/asha-rao-1234567890/",
                  "Please reset your password before Monday.", "Best regards,\nAsha",
                  "Asha Rao\n12B Hill Road\nPune\n411001", "Asha Rao\n+91 98765 43210\nrohan@example.com",
                  "We grew 25% in Q3FY26 after COVID-19, open at 10:30 (UTC+5:30), on Windows11.",
                  "Asha\nlinkedin.com/in/asha-rao-99"):
            self.assertFalse(snippets.looks_secret(t), t)

    def test_a_time_range_is_no_secret(self):
        for t in ("10:30am-6pm", "10am-6pm", "9:30-18:00", "10:30AM - 6PM", "(10.30 a.m.\u20136.00 p.m.)",
                  "Hours 10:30am-6pm", "Mon-Fri 10:30am-6pm", "We are open 10:30am-6pm daily.",
                  "Free slots:\n10:30am-6pm\n2pm-3pm", "Call 98765 43210, 10-6pm"):
            self.assertFalse(snippets.looks_secret(t), t)

    def test_a_time_range_opens_no_door(self):
        for t in ("asha:10am-6pm", "10:30am-Kx9!mQ2z", "10am-6pm99x!", "Kx9!mQ2z 10am-6pm", "asha\nhunter2\n10am-6pm",
                  "my password is 10:30am-6pm", "pin: 10:30am-6pm", "OTP 482913, 10am-6pm", "25:30am-6pm",
                  "4111 1111 1111 1111 10am-6pm"):
            self.assertTrue(snippets.looks_secret(t), t)

    def test_too_long_unsure_and_unreadable(self):
        self.w.sel, self.w.clip = "", "word " * 1001
        self.assertEqual(self.say("save this as my intro"), snippets.TOO_LONG)
        self.tools.screen_allowed = False
        self.assertEqual(self.say("save this as my intro"), snippets.AT_PC)
        self.tools.screen_allowed = True
        self.file.write_text("{broken", encoding="utf-8")
        self.w.clip = INTRO
        self.assertEqual(self.say("save this as my intro"), snippets.UNREADABLE)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "{broken")


class Insert(Base):
    def test_one_line_is_typed(self):
        self.have(intro=INTRO)
        self.assertEqual(self.say("insert my intro"), "Inserted your intro.")
        self.assertEqual(self.acted(), [("typed", INTRO)])
        self.assertEqual(self.w.clip, "his own copy")

    def test_lines_are_pasted_and_his_copy_comes_back(self):
        self.have(intro=LONG)
        self.w.exe, self.w.title = "whatsapp.exe", "WhatsApp"
        self.assertEqual(self.say("insert my intro"), "Inserted your intro.")
        self.assertEqual(self.acted(), [("paste", LONG.replace("\n", "\r\n"))])
        self.assertEqual(self.w.clip, "his own copy")

    def test_a_picture_on_the_clipboard_is_never_lost(self):
        self.have(intro=LONG)
        self.w.kind = "other"
        self.assertEqual(self.say("insert my intro"), selected.CANT_KEEP)
        self.assertEqual(self.w.done, [])

    def test_never_there(self):
        self.have(intro=INTRO, long=LONG)
        for change, text in (
                ({"box": dict(self.w.box, password=True)}, "intro"), ({"box": dict(self.w.box, name="Card number")}, "intro"),
                ({"exe": "windowsterminal.exe"}, "intro"), ({"shell": True}, "intro"),
                ({"exe": "code.exe", "box": dict(self.w.box, cls="xterm-helper-textarea")}, "long"),
                ({"exe": "brave.exe", "url": "https://accounts.google.com/signin", "title": "Sign in"}, "intro"),
                ({"box": None}, "long"), ({"box": None, "exe": "brave.exe", "url": "https://example.com"}, "intro")):
            with self.subTest(change), mock.patch.multiple(self.w, **change):
                self.assertNotIn("Inserted", self.say(f"insert my {text}"))
                self.assertEqual(self.acted(), [])

    def test_the_window_changes(self):
        self.have(intro=INTRO, long=LONG)
        for name in ("intro", "long"):
            with mock.patch.object(typer, "_same_place", lambda *a: False):
                self.assertEqual(self.say(f"insert my {name}"), typer.CHANGED)
        self.assertEqual((self.acted(), self.w.clip), ([], "his own copy"))

    def test_unsure_wake_and_terminate(self):
        self.have(intro=INTRO)
        self.cancel.set()
        self.assertEqual(self.say("insert my intro"), "")
        self.tools.screen_allowed = False
        self.assertEqual(self.say("insert my intro"), snippets.AT_PC)
        self.assertEqual(self.acted(), [])


class Forget(Base):
    def undo(self, do):
        """ "undo" as the app does it: its last command was this one."""
        self.app._last_cmd = {"tool": "snippet", "args": {"do": do}, "at": stage.WORLD.clock() + 1}
        got = stage.match("undo that")
        self.assertEqual(got, ("move_windows", {"which": "back"}))
        return stage.plan(*got).run()

    def test_forget_undo_and_bring_back(self):
        self.have(intro=INTRO)
        self.assertIn("aside", self.say("forget my intro"))
        self.assertEqual(self.saved(), {})
        self.assertIn(INTRO, self.file.read_text(encoding="utf-8"))
        self.assertIn("bring back my intro", self.say("insert my intro"))
        self.assertEqual(self.undo("forget"), "Your intro is back.")
        self.assertEqual(self.saved(), {"intro": INTRO})
        self.say("forget my intro")
        self.assertEqual(self.say("bring back my intro"), "Your intro is back.")
        self.assertEqual(self.saved(), {"intro": INTRO})

    def test_saving_over_one_keeps_the_old(self):
        self.have(intro="The old one")
        self.w.clip = INTRO
        self.assertIn("old text is put aside", self.say("save what I copied as my intro"))
        self.assertEqual(self.undo("save"), "Your intro is back.")
        self.assertEqual(self.saved(), {"intro": "The old one"})
        self.assertIn(INTRO, self.file.read_text(encoding="utf-8"))       # the new one is aside now

    def test_undo_after_an_insert_keeps_the_saved_text(self):
        self.w.clip = INTRO
        self.say("save what I copied as my intro")
        self.say("insert my intro")
        self.app._last_cmd = {"tool": "snippet", "args": {"do": "insert"}, "at": stage.WORLD.clock() + 1}
        got = stage.match("undo that")
        if got:
            stage.plan(*got).run()
        self.assertEqual(self.saved(), {"intro": INTRO})

    def test_list(self):
        self.assertIn("None is saved yet", self.say("what snippets do I have"))
        self.have(intro=INTRO, address="12 Hill Road")
        self.assertEqual(self.say("what snippets do I have"), "You have 2: address, intro.")


if __name__ == "__main__":
    unittest.main()
