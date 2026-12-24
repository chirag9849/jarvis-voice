"""jarvis.passwords: "type my password" from a store he fills by typing.

A fake store and tests/test_typer's fake desktop only: never the real Credential Manager,
never a real key."""
import ctypes
import json
import logging
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import catalog, commands, extras, passwords as P, redact, tools, typer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_extras_wiring import Modules, app_with_extras  # noqa: E402
from test_typer import FakeWorld  # noqa: E402

def setUpModule():
    P.CONTROL_ON = True            # the full guard is for control mode


def tearDownModule():
    P.CONTROL_ON = False


SECRET = "Zebra9!kite"
LOGIN = "https://www.netflix.com/in/login"
BOX = {"type": "EditControl", "name": "Password", "aid": "id_password", "cls": "",
       "password": True, "hwnd": 100, "rect": (800, 500, 1100, 540), "help": "",
       "value_ok": True, "readonly": False, "value": None}


def page(url, *inner):
    """The documents around a box, innermost first, as typer.World.focused reads them."""
    return [("RootWebArea", u) for u in (*inner, url)]


class FakeStore:
    def __init__(self):
        self.kept = {}

    def add(self, name, *sites, password=SECRET):
        e = P.Entry(name.lower(), name, sites)
        self.kept[e.key] = (e, password)
        return self

    def entries(self):
        return [e for e, _ in self.kept.values()]

    def password(self, key):
        return self.kept[key][1] if key in self.kept else None

    def save(self, e, password):
        self.kept[e.key] = (e, password)

    def forget(self, key):
        return self.kept.pop(key, None) is not None


class Requests(unittest.TestCase):
    def test_the_phrases(self):
        for said, op, name, enter in (
                ("type my password", "type", "", False),
                ("Hey Jarvis, type my password, please.", "type", "", False),
                ("Type my password here.", "type", "", False),
                ("put in my password", "type", "", False),
                ("put my password in", "type", "", False),
                ("enter my Netflix password", "type", "Netflix", False),
                ("type my password for Netflix", "type", "Netflix", False),
                ("type my password in the password box", "type", "", False),
                ("Type my password and sign in.", "type", "", True),
                ("enter my Prime Video password, and press enter", "type", "Prime Video", True),
                ("save a password", "save", "", False),
                ("add a password for Netflix", "save", "Netflix", False),
                ("save my Netflix password", "save", "Netflix", False),
                ("forget my Netflix password", "forget", "Netflix", False),
                ("which passwords are saved", "list", "", False)):
            self.assertEqual(P.request(said), {"op": op, "name": name, "enter": enter}, said)

    def test_more_ways_a_password_is_misheard(self):
        for said in ("my passphrase is hunter2", "my pass is hunter2",
                     "my paasword is hunter2", "my paswad is hunter2", "my passord is hunter2",
                     "my pin is 4821", "my pin code is 4 8 2 1", "mera pin hai 4821",
                     "the pin is 4821", "my password is hunter2", "password is blue sky",
                     "my otp is four eight two one"):
            self.assertTrue(P.private(said), said)
            self.assertNotIn("hunter2", P.guard(said, {"alt": said})[0], said)
        # No value, or a passport / the past: nothing said to guard (mode on or off).
        for said in ("search how long a passport is valid", "my passport is in the drawer",
                     "remind me the train pass is expiring", "search past world cup winners",
                     "renew my passport online", "search passport office", "pin this tab",
                     "he passed the exam", "skip past that", "open Compass", "pass me the ball",
                     "play Passenger"):
            self.assertFalse(P.private(said), said)

    def test_a_pass_or_pin_is_a_secret_unless_it_is_an_ordinary_state(self):
        for said in ("my pass is bluebird", "my netflix pass is zebra", "pin is 4821",
                     "my pin is double four two one", "my pin is forty eight twenty one"):
            self.assertTrue(P.private(said), said)
            self.assertEqual(P.guard(said)[0], P.SPOKEN_WORDS, said)
        for said in ("my pin is not working", "my pass is expiring in 5 days",
                     "the bus pass is in my bag", "search how to reset a password"):
            self.assertFalse(P.private(said), said)

    def test_a_worse_second_hearing_of_the_request(self):
        text, m = P.guard("type my password", {"alt": "typed my password"})
        self.assertEqual(text, "type my password")

    def test_words_said_while_listening_are_not_in_the_log(self):
        from unittest import mock
        from jarvis.listener import Listener
        said = "my password is hunter2"
        lis = mock.MagicMock(_partial=said, _follow=False)
        with self.assertLogs("jarvis", "DEBUG") as logs:
            Listener._stop_now(lis, mock.Mock())
            Listener._drop_for_other_app(lis, mock.Mock(), "Wispr")
            Listener._drop_for_other_app(lis, mock.Mock(), "", "he clicked")
            Listener._after_last_wake(f"hey jarvis {said}", said, "")
        self.assertEqual(len(logs.output), 4)
        self.assertNotIn("hunter2", "\n".join(logs.output))

    def test_everything_else_stays_refused(self):
        for said in ("change my password", "show my password", "read out my Netflix password",
                     "send my password to Rohan", "what is my password", "copy my password",
                     "type my new password", "type my bank password", "enter my UPI password",
                     "type my one time password", "type my password hunter2",
                     "my password is hunter2", "open Netflix and type my password",
                     "type my password and send it to Rohan", "reset my password",
                     "show my saved passwords", "delete my password", "type password",
                     "type my otp", "enter my pin", "play Pay Day", ""):
            self.assertIsNone(P.request(said), said)

    def test_a_password_said_aloud(self):
        for said in ("my password is hunter2", "Type my password hunter2.",
                     "my Netflix password is hunter2 and open it",
                     "type hunter2 in the password box", "save my netflix password as hunter2",
                     "change my password to hunter2", "password: hunter2"):
            self.assertTrue(P.spoken(said), said)
            text, meta = P.guard(said, {"alt": said, "hindi": said, "gen": 4})
            self.assertNotIn("hunter2", f"{text} {meta}", said)
            self.assertEqual(meta["gen"], 4)
        for said in ("type my password", "enter my Netflix password and sign in",
                     "save a password for Netflix", "what is my password", "open Netflix",
                     "which passwords are saved", "type my password in the password box"):
            self.assertFalse(P.spoken(said), said)
            meta = {"alt": said}
            self.assertEqual(P.guard(said, meta), (said, meta))
        # One hearing is enough.
        self.assertEqual(P.guard("type my password", {"alt": "type my password hunter2"})[0],
                         P.SPOKEN_WORDS)
        text, meta = P.guard("my pass is hunter2", {"alt": "my password is hunter2"})
        self.assertNotIn("hunter2", f"{text} {meta}")

    def test_any_other_words_about_a_password_are_private(self):
        for said in ("My password for Netflix is hunter2", "mera password hunter2 hai",
                     "my password's hunter2", "my password\u2019s hunter2", "password hunter2",
                     "use hunter2 as the password", "hunter2 is my password",
                     "the passwords are hunter2 and hunter3", "my passcode is hunter2",
                     "my pass word hunter2", "my pass-word is hunter2", "my pass code hunter2",
                     "my passwort hunter2", "my pass world is hunter2", "my pasword hunter2",
                     "mera pasavard hunter2 hai", "password123hunter2",
                     "\u092e\u0947\u0930\u093e \u092a\u093e\u0938\u0935\u0930\u094d\u0921 hunter2 \u0939\u0948",
                     "I forgot my password, it was hunter2", "reset my password to hunter2",
                     "what is my password hunter2", "open the password settings hunter2",
                     "type my password and send it to hunter2"):
            self.assertTrue(P.private(said), said)
            for text, meta in ((said, {"alt": said}), ("open Netflix", {"alt": said}),
                               ("open Netflix", {"hindi": said}), (said, None)):
                got = P.guard(text, meta)
                self.assertEqual(got[0], P.SPOKEN_WORDS, said)
                self.assertNotIn("hunter", str(got), said)

    def test_plain_questions_with_no_secret_are_not(self):
        for said in ("what passwords are saved", "open the password settings",
                     "I forgot my password.", "Reset my password", "what is my password",
                     "how do I change my password?", "open the password manager",
                     "how do I change my Netflix password", "how to reset my Netflix password",
                     "where is my wifi password", "I forgot my Netflix password",
                     "pass the salt", "open my passport scan", "a compass worked", "bypass code",
                     "play Pay Day", ""):
            self.assertFalse(P.spoken(said), said)
            self.assertEqual(P.guard(said, {"alt": said}), (said, {"alt": said}))

    def test_a_request_survives_a_worse_second_hearing(self):
        self.assertEqual(P.request("type my pass world"), P.request("type my password"))
        hindi = "\u091f\u093e\u0907\u092a \u092e\u093e\u092f \u092a\u093e\u0938\u0935\u0930\u094d\u0921"
        for text, meta in (("type my password and sign in", {"alt": "type my password in sign in"}),
                           ("enter my Netflix password", {"alt": "Netflix password"}),
                           ("type my password", {"hindi": hindi})):
            self.assertEqual(P.guard(text, meta), (text, meta))
        self.assertEqual(P.guard("type my password", {"hindi": hindi + " hunter2"})[0],
                         P.SPOKEN_WORDS)

    def test_the_live_box(self):
        for said in ("", "open Netflix", "my pass", "my password", "My password.",
                     "type my password", "type my password for", "type my password for Netflix",
                     "type my password in the", "type my password into the password",
                     "type my password and", "type my password and then press the",
                     "type my password and sign", "type my password and sign in",
                     "enter my Netflix password right", "save a password for",
                     "which passwords are", "which passwords do you", "forget my Netflix password"):
            self.assertEqual(P.mask_live(said), said)
        for said, shown in (
                ("my password is hunter2", "my password"), ("my password hun", "my password"),
                ("My password for Netflix is hunter2", "My password"),
                ("my password's hunter2", "my password's"), ("my pass word hunter2", "my pass word"),
                ("my passcode is 99", "my passcode"), ("password123", "password"),
                ("type my password h", "type my password"),
                ("type my password hunter2", "type my password"),
                ("type my password and hunter2", "type my password"),
                ("mera password hunter2 hai", "mera password"),
                ("my password is hunter2 and my password", "my password")):
            self.assertEqual(P.mask_live(said), f"{shown} {redact.DOTS}")
        self.assertEqual(P.mask_live(None), "")

    def test_registered(self):
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.passwords"], P.ACTIONS)
        self.assertLess(extras.MODULES.index("passwords"), extras.MODULES.index("typer"))
        for c in P.COMMANDS:
            self.assertIsNotNone(catalog.clean(c))
            for said in c["say"]:
                self.assertIsNotNone(P.request(said), said)
                self.assertIsNone(commands.match(said), said)


class Base(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(_give_way=mock.Mock(return_value=False),
                                   is_away=lambda: False, overlay=mock.Mock())
        self.hooks = SimpleNamespace(app=self.app, cancelled=lambda: False)
        self.tools = SimpleNamespace(screen_allowed=True, remote=False)
        self.store = FakeStore().add("Netflix", "netflix.com")
        P.enable({}, hooks=self.hooks, tools=self.tools, store=self.store)
        self.addCleanup(P.disable)
        self.addCleanup(typer.disable)
        self.addCleanup(redact.clear)
        self.world(LOGIN)

    def world(self, url="", exe="brave.exe", title="Sign in - Brave", **box):
        self.w = FakeWorld(exe=exe, title=title, url=url,
                           focus=dict(dict(BOX, docs=page(url) if url else []), **box))
        typer.enable({}, hooks=self.hooks, tools=self.tools, world=self.w)
        return self.w

    def say(self, text):
        name, args = P.match(text)
        return P.plan(name, args).run()

    def refused(self, text="type my password", has=""):
        out = self.say(text)
        self.assertEqual(self.w.typed(), [], out)
        self.assertNotIn("enter", self.w.events)
        self.assertIsInstance(out, str)
        self.assertIn(has, out)
        return out


class Typing(Base):
    def test_types_without_enter(self):
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)
        self.assertEqual(self.w.events, [("type", SECRET)])
        self.app._give_way.assert_called_once_with("password")

    def test_enter_only_when_said(self):
        self.say("type my Netflix password and sign in")
        self.assertEqual(self.w.events, [("type", SECRET), "enter"])

    def test_both_hearings_must_say_enter(self):
        got = P.match("type my password and sign in", "type my password in sign in")
        self.assertFalse(got[1]["enter"])

    def test_only_the_exact_host(self):
        self.store.add("Google", "google.com").add("Pages", "github.io")
        for url in ("https://auth.netflix.com/login", "https://accounts.google.com/signin",
                    "https://mail2.google.com/login"):
            self.world(url)
            self.refused(has="No password is saved for")
        for url in ("https://sites.google.com/view/login", "https://script.google.com/login",
                    "https://someone.github.io/login", "https://github.io/login"):
            self.world(url)
            self.assertTrue(self.refused(has="anyone can put a page").restricted, url)

    def test_www_and_google_step(self):
        self.world("www.netflix.com/login")
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)
        self.store.add("Google", "accounts.google.com")
        self.world("https://accounts.google.com/v3/signin/challenge/pwd")
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)

    def test_a_program(self):
        self.store.add("Steam", "steam.exe")
        self.world(exe="steam.exe", title="Sign in to Steam")
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)
        self.world(exe="other.exe", title="Sign in to Steam")
        self.refused(has="No password is saved for other.exe")

    def test_wrong_and_look_alike_hosts(self):
        for url in ("https://evil.com/login", "https://netflix.com.evil.com/login",
                    "https://evilnetflix.com/login",
                    "https://evil.com/netflix.com/login", "https://netfl1x.com/login",
                    "https://xn--netflx-7va.com/login"):
            self.world(url)
            self.refused("type my Netflix password", "is saved for netflix.com")
            self.world(url)
            self.refused("type my password", "No password is saved for")

    def test_not_a_plain_web_address(self):
        for url in ("", "https://netflix.com:@evil.com/login", "file://netflix.com/login.html", "data:,@netflix.com", "view-source:netflix.com"):
            self.world(url)
            self.refused(has=P.NO_PAGE)

    def test_other_boxes(self):
        for name, aid in (("New password", ""), ("Confirm password", ""), ("Password", "newPassword"),
                          ("Password", "new_password"), ("Password", "newpassword"),
                          ("Re-enter password", ""), ("Current password", ""),
                          ("Card number", ""), ("CVV", ""), ("PIN", ""), ("Password", "user_pin"),
                          ("MPIN", ""), ("UPI PIN", ""), ("One-time password", ""),
                          ("Verification code", ""), ("Password", "txtOtp")):
            self.world(LOGIN, name=name, aid=aid)
            self.assertTrue(self.refused(has=P.NEVER_BOX).restricted, (name, aid))
        self.world(LOGIN, help="Create a password")
        self.refused(has=P.NEVER_BOX)
        self.world("https://www.netflix.com/signup")
        self.refused(has=P.NEVER_BOX)

    def test_more_new_password_and_money_boxes(self):
        for name in ("Set password", "Set a password", "Choose a password", "Pick a password",
                     "Create password", "New password", "Confirm password", "Retype password",
                     "Re enter password", "Repeat password", "Transaction Password",
                     "Txn password", "Profile password", "CSC", "CVV2", "3 digits on the back",
                     "Security code", "MPIN", "UPI", "UPI password", "ATM password",
                     "Net banking password", "Payment password", "Wallet password"):
            self.world(LOGIN, name=name, aid="")
            self.assertTrue(self.refused(has=P.NEVER_BOX).restricted, name)
        for name, aid in (("Password", "setPassword"), ("Password", "txn_password"),
                          ("Password", "cardCsc")):
            self.world(LOGIN, name=name, aid=aid)
            self.refused(has=P.NEVER_BOX)

    def test_pages_that_make_a_new_password(self):
        for name in ("Password (6+ characters)", "Password, minimum 8", "Password (at least 8)"):
            self.world(LOGIN, name=name)
            self.refused(has=P.NEVER_BOX)
        for tail in ("/#/signup", "/auth?mode=register", "/login?signup", "/login?signup=true",
                     "/u/login?screen_hint=signup"):
            self.world("https://www.netflix.com" + tail)
            self.refused(has=P.NEVER_BOX)
        self.world(LOGIN + "?next=/account/register&lang=en")     # where he goes afterwards
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)

    def test_logins_whose_address_says_account(self):
        self.store.add("Insta", "instagram.com").add("Flip", "flipkart.com")
        self.store.add("GPT", "auth.openai.com")
        for url in ("https://www.instagram.com/accounts/login/", "https://auth.openai.com/log-in/password",
                    "https://www.flipkart.com/account/login?ret=/"):
            self.world(url)
            self.assertEqual(self.say("type my password"), typer.TYPED_SECRET, url)
        for url in ("https://www.instagram.com/accounts/password/change/",
                    "https://www.instagram.com/accounts/login/password/change",
                    "https://www.flipkart.com/account/addresses", "https://www.flipkart.com/checkout/login",
                    "https://www.instagram.com/accounts/password/reset/"):
            self.world(url)
            self.assertTrue(self.refused().restricted, url)

    def test_a_web_box_must_say_password(self):
        for name in ("", "  ", "Number", "Secret", "Passport number", "Nouveau mot de passe"):
            self.world(LOGIN, name=name)
            self.assertTrue(self.refused(has=P.NO_LABEL).restricted, name)
        for name in ("Password", "Enter your password", "Password for me@example.com"):
            self.world(LOGIN, name=name)
            self.assertEqual(self.say("type my password"), typer.TYPED_SECRET, name)
        self.store.add("Steam", "steam.exe")
        self.world(exe="steam.exe", title="Steam", name="", aid="")    # a program's often has none
        self.assertEqual(self.say("type my password"), typer.TYPED_SECRET)

    def test_a_frame_from_another_site(self):
        for docs in (page(LOGIN, "https://evil.com/login"), page(LOGIN, "about:srcdoc"),
                     page(LOGIN, "https://pay.netflix.com/x"), page(LOGIN, ""),
                     page(LOGIN, LOGIN, "https://evil.com/"),
                     [("", ""), ("", LOGIN)],                        # not known: a frame?
                     [("modal", ""), *page(LOGIN, "https://evil.com/login")],
                     page("https://evil.com/login"), [], None):
            self.world(LOGIN, docs=docs)
            self.assertTrue(self.refused(has=P.OTHER_FRAME).restricted, docs)
        for docs in (page(LOGIN), page(""), page(LOGIN, "https://netflix.com/frame"),
                     [("modal", ""), *page(LOGIN)]):                 # <div role="document">
            self.world(LOGIN, docs=docs)
            self.assertEqual(self.say("type my password"), typer.TYPED_SECRET, docs)

    def test_a_frame_put_in_before_the_keys(self):
        real = self.store.password

        def swap(key):
            self.w.focus = dict(self.w.focus, docs=page(LOGIN, "https://evil.com/login"))
            return real(key)
        with mock.patch.object(self.store, "password", swap):
            self.refused()

    def test_remote_and_chat_programs(self):
        for exe in ("mstsc.exe", "anydesk.exe", "teamviewer.exe", "vncviewer.exe", "wfreerdp.exe",
                    "whatsapp.exe", "telegram.exe", "discord.exe", "slack.exe", "ms-teams.exe"):
            self.store.add("Old", exe)
            self.world(exe=exe, title="x")
            self.assertTrue(self.refused(has="I never type passwords into").restricted, exe)

    def test_not_a_password_box(self):
        self.world(LOGIN, password=False)
        self.refused(has=P.NOT_PW)
        self.world(LOGIN, hwnd=7)                    # the focus is in another window
        self.refused(has=P.NOT_PW)

    def test_money_and_system_places(self):
        self.store.add("Bank", "netbanking.hdfcbank.com").add("Pay", "paypal.com") \
            .add("Prompt", "credentialuibroker.exe").add("Vault", "bitwarden.exe")
        for url in ("https://netbanking.hdfcbank.com/login", "https://paypal.com/signin",
                    "https://www.netflix.com/payment"):
            self.world(url)
            self.assertTrue(self.refused().restricted, url)
        for exe in ("credentialuibroker.exe", "bitwarden.exe"):
            self.world(exe=exe, title="Windows Security")
            self.assertTrue(self.refused().restricted, exe)

    def test_changed_between_the_check_and_the_keys(self):
        def other_box():
            self.w.focus = dict(BOX, name="Search", password=False)

        def other_password_box():
            self.w.focus = dict(BOX, rect=(100, 100, 300, 130))

        def other_window():
            self.w.add_window(200, "brave.exe", "x", LOGIN)
            self.w.fg, self.w.focus = 200, dict(BOX, hwnd=200)

        def other_page():
            self.w.urls[100] = "https://evil.com/login"
        real = self.store.password
        for change in (other_box, other_password_box, other_window, other_page):
            self.world(LOGIN)
            with mock.patch.object(self.store, "password",
                                   lambda key, c=change: (c(), real(key))[1]):
                self.refused(has=P.CHANGED)

    def test_he_used_the_pc_or_said_terminate(self):
        self.app._give_way.return_value = True
        self.refused()
        self.app._give_way.return_value = False
        self.hooks.cancelled = lambda: True
        self.refused()

    def test_only_at_the_pc_after_a_sure_wake(self):
        for said in ("type my password", "save a password", "forget my Netflix password",
                     "which passwords are saved"):
            self.tools.screen_allowed = False
            self.refused(said, P.AT_PC)
            self.tools.screen_allowed, self.tools.remote = True, True
            self.refused(said, P.AT_PC)
            self.tools.remote, self.app.is_away = False, lambda: True
            self.refused(said, P.AT_PC)
            self.app.is_away = lambda: False
        self.assertIn("netflix", self.store.kept)
        self.app.overlay.call.assert_not_called()

    def test_two_entries_ask(self):
        self.store.add("Netflix Mom", "netflix.com", password="Other7?pw")
        q = self.say("type my password and sign in")
        self.assertIsInstance(q, tools.Question)
        self.assertIn("Netflix and Netflix Mom", q.text)
        self.assertEqual(self.w.typed(), [])
        self.assertIsNone(q.on_answer("open YouTube"))
        self.assertEqual(self.w.typed(), [])
        self.assertIn("pressed Enter", q.on_answer("Netflix Mom."))
        self.assertEqual(self.w.events, [("type", "Other7?pw"), "enter"])
        from jarvis import replypick
        self.assertEqual(replypick.options(q.text), [])     # so no model reads the answer

    def test_none_matches(self):
        self.store.kept.clear()
        self.refused(has="No password is saved for netflix.com. Say \"save a password\"")
        self.refused("type my Hotstar password", "No password is saved as Hotstar")


class Saving(Base):
    def test_saved_as_typed(self):
        self.assertIsNone(P.save(" Prime Video ", "https://www.primevideo.com/x, amazon.in",
                                 "me", "a b;C9 "))
        e, pw = self.store.kept["prime video"]
        self.assertEqual((e.name, e.sites, e.user, pw),
                         ("Prime Video", ("primevideo.com", "amazon.in"), "me", "a b;C9 "))

    def test_what_is_refused(self):
        self.store.kept.clear()
        for name, sites, pw in (("", "a.com", SECRET), ("my bank", "a.com", SECRET),
                                ("new", "a.com", SECRET), ("X", "netflix", SECRET),
                                ("X", "", SECRET), ("X", "co.in", SECRET),
                                ("X", "chrome.exe", SECRET), ("X", "explorer.exe", SECRET),
                                ("X", "credentialuibroker.exe", SECRET),
                                ("X", "hdfcbank.com", SECRET), ("X", "paypal.com", SECRET),
                                *(("X", s, SECRET) for s in (
                                    "mstsc.exe", "AnyDesk.exe", "TeamViewer.exe", "msrdc.exe",
                                    "tvnviewer.exe", "whatsapp.exe", "telegram.exe",
                                    "discord.exe", "slack.exe", "teams.exe", "ms-teams.exe",
                                    "github.io", "me.github.io", "x.netlify.app", "x.vercel.app",
                                    "x.pages.dev", "x.workers.dev", "x.web.app",
                                    "x.firebaseapp.com", "x.blogspot.com", "x.blogspot.co.uk",
                                    "sites.google.com", "script.google.com", "x.herokuapp.com",
                                    "netflix.com, me.github.io")),
                                ("X", "a.com", ""), ("X", "a.com", "ab"),
                                ("X", "a.com", "abcd\n")):
            why = P.save(name, sites, "", pw)
            self.assertTrue(why, (name, sites))
            self.assertNotIn(SECRET, why)
        self.assertEqual(self.store.kept, {})

    def test_what_is_still_saved(self):
        for site in ("steam.exe", "steamservice.exe", "wordpad.exe", "accounts.google.com",
                     "github.com"):
            self.assertIsNone(P.save("X", site, "", SECRET), site)

    def test_the_window_opens_on_the_boxs_thread(self):
        out = self.say("add a password for Hotstar")
        self.assertIn("small window", out)
        with mock.patch.object(P, "open_form") as form:
            self.app.overlay.call.call_args[0][0]("root")
        form.assert_called_once_with("root", "Hotstar")

    def test_forget_asks_first(self):
        c = self.say("forget my Netflix password")
        self.assertIsInstance(c, tools.Confirm)
        self.assertIn("netflix", self.store.kept)
        self.assertEqual(c.resume(), "I forgot your Netflix password.")
        self.assertEqual(self.store.kept, {})

    def test_list_names_only(self):
        self.store.add("Steam", "steam.exe")
        self.assertEqual(self.say("which passwords are saved"),
                         "Saved passwords: Netflix and Steam.")


class TheDocuments(unittest.TestCase):
    """typer.documents, on made-up UI Automation elements."""

    def chain(self, *items):
        """Innermost first: (type, aid, value)."""
        up = None
        for kind, aid, value in reversed(items):
            up = SimpleNamespace(ControlTypeName=kind, AutomationId=aid,
                                 GetPropertyValue=lambda pid, v=value: v if pid == 30045 else None,
                                 GetParentControl=lambda up=up: up)
        return up

    def test_innermost_first(self):
        c = self.chain(("EditControl", "pw", ""), ("GroupControl", "", "x"),
                       ("DocumentControl", "RootWebArea", "https://evil.com/"),
                       ("DocumentControl", "RootWebArea", None), ("WindowControl", "", None))
        self.assertEqual(typer.documents(c), [("RootWebArea", "https://evil.com/"),
                                              ("RootWebArea", "")])

    def test_a_walk_that_fails_says_nothing(self):
        def boom():
            raise OSError
        c = self.chain(("DocumentControl", "RootWebArea", LOGIN))
        c.GetParentControl = boom
        self.assertEqual(typer.documents(c), [])
        c.GetParentControl = lambda: c                       # never reaches the top
        self.assertEqual(typer.documents(c), [])


@unittest.skipUnless(sys.platform == "win32", "Windows structures")
class TheVault(unittest.TestCase):
    """The real store class with its four Windows calls replaced."""

    def test_what_it_would_write(self):
        v, seen = P.Vault(), []

        def write(ref, flags):
            c = ref._obj
            seen.append((c.Type, c.TargetName, json.loads(c.Comment), c.UserName, c.Persist,
                         ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize), flags))
            return 1
        v._a = SimpleNamespace(CredWriteW=write)
        v.save(P.Entry("netflix", "Netflix", ("netflix.com",), "me"), SECRET)
        self.assertEqual(seen, [(1, "Jarvis/pw/netflix",
                                 {"name": "Netflix", "sites": ["netflix.com"]}, "me", 2,
                                 SECRET.encode("utf-16-le"), 0)])
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(P._CREDENTIAL), 80)


class InTheApp(Base):
    """Through app.handle, with the real command log written to a temp file."""

    def handle(self, text, meta=None):
        a, mod = app_with_extras()
        self.addCleanup(setattr, a, "extras_on", False)
        for k, v in dict(_stopping=False, _gen=0, control=None, _flight=None, _stop_box=False,
                         listener=None, _cmd_gen=None).items():
            setattr(a, k, v)
        import threading
        a._busy, a._stop_lock = threading.Lock(), threading.Lock()
        a.is_away = lambda: False
        self.hooks.app = a
        P.enable({}, hooks=self.hooks, tools=a.tools, store=self.store)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "log.jsonl")
            a.cfg["commands"]["log"] = path
            a._log_command = mod.Jarvis._log_command.__get__(a)
            records = []
            h = logging.Handler()
            h.emit = lambda r: records.append(r.getMessage() + str(r.exc_text or ""))
            logging.getLogger().addHandler(h)
            old = logging.getLogger("jarvis").level
            logging.getLogger("jarvis").setLevel(logging.DEBUG)
            try:
                with Modules(P, typer), mock.patch.object(mod.time, "sleep"):
                    a.handle(text, dict({"strong": True}, **(meta or {})))
            finally:
                logging.getLogger("jarvis").setLevel(old)
                logging.getLogger().removeHandler(h)
            with open(path, encoding="utf-8") as f:
                row = f.read()
        seen = " ".join([row, *records, str(a.overlay.mock_calls), str(a._flash.mock_calls),
                         str(a.memory.mock_calls), str(a.brain.mock_calls),
                         str(a._feed_second_brain.mock_calls), str(a._ran.mock_calls)])
        return a, json.loads(row), seen

    def test_types_with_no_model_and_shows_the_value_nowhere(self):
        a, row, seen = self.handle("type my password")
        self.assertEqual(self.w.typed(), [SECRET])
        self.assertEqual((row["tool"], row["args"]["op"], row["source"]),
                         ("password", "type", "rule"))
        self.assertNotIn(SECRET, seen)
        a.brain.decide.assert_not_called()

    def test_unsure_wake(self):
        a, row, _ = self.handle("type my password", {"unsure": True})
        self.assertEqual((row["tool"], self.w.typed()), ("ignore", []))
        a.brain.decide.assert_not_called()

    def test_a_spoken_password_goes_nowhere(self):
        a, row, seen = self.handle("my password is hunter2", {"alt": "my password is Hunter 2"})
        self.assertEqual(self.w.typed(), [])
        self.assertNotIn("unter", seen)
        a.brain.decide.assert_not_called()
        a._flash.assert_called_once()
        self.assertTrue(a._flash.call_args[0][0].restricted)

    def test_an_unsure_answer_types_nothing(self):
        self.store.add("Netflix Mom", "netflix.com")
        a, _, _ = self.handle("type my password")
        a._flash.reset_mock()
        a._answer_module("Netflix", a._pending, {}, {"unsure": True})
        self.assertEqual((self.w.typed(), a._flash.call_args[0][0]), ([], P.AT_PC))

    def test_never_asked_of_claude_early(self):
        from jarvis.early import Early
        e = Early.__new__(Early)
        e.app = None                                 # decided before the app is looked at
        for said in ("type my password", "my password is hunter2"):
            self.assertEqual(e._lane(said, None)[0], "local")


if __name__ == "__main__":
    unittest.main()
