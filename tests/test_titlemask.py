"""jarvis.titlemask, and every place a window or tab title goes to Claude, the log or data/.
Fakes only: no real window, no Claude. Names and codes are made up."""
from __future__ import annotations

import json
import logging
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import agent, history, livestate, memory, summarize, titlemask, wincontrol
from tests.test_history import World as HistoryWorld
from tests.test_livestate import FakeLS, entry
from tests.test_wincontrol import FakeWin, FakeWorld

GMAIL = "482913 is your code - Gmail"

# Made-up numbers in odd spellings (See's lists, 2026-12-22): a text and the digits that may not come out.
ODD_CARDS = [
    ("Card:4111111111111111", "4111111111111111"), ("card#5555-5555-5555-4444", "555555555555"),
    ("Visa.4539148803436467.", "4539148803436467"), ("CC=378282246310005", "378282246310005"),
    ("(no.3782 822463 10005)", "3782822463"), ("Your card,4111111111111111,is ready", "4111111111111111"),
    ("Kartennr.4111.1111.1111.1111", "411111111111"), ("card4111111111111111", "4111111111111111"),
    ("4111111111111111expires 12/29", "4111111111111111"),
    ("no. 4111 \u2013 1111 \u2013 1111 \u2013 1111", "411111111111"),
    ("card 4111\xa01111\xa01111\xa01111", "411111111111"),
    ("Debit card...4111111111111111", "4111111111111111"), ("#4111111111111111", "4111111111111111"),
    ("card no.4111 1111 1111 1111/12/29/482", "411111111111"), ("v4111111111111111", "4111111111111111"),
    ("no.:5555555555554444", "5555555555554444"), ("card_5555555555554444_front", "5555555555554444"),
    ("1.4111111111111111", "4111111111111111"), ("card\u20394111111111111111\u203a", "4111111111111111"),
    ("Card no.\u200b4111111111111111", "4111111111111111"), ("Karte-4111111111111111", "4111111111111111"),
    ("*4111111111111111*", "4111111111111111"),
    ("Card no.\u096a\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967\u0967",
     "\u0967\u0967\u0967\u0967\u0967\u0967"),
    ("Pay with card no:4111111111111111,exp", "4111111111111111"),
    ("PAN=5555555555554444;", "5555555555554444"), ("cardno4111111111111111", "4111111111111111"),
    ("4111 1111 1111 1111.", "411111111111"), ("4111/1111/1111/1111", "411111111111"),
    ("4111  1111  1111  1111", "411111111111"), ("[4111111111111111]", "4111111111111111"),
    ("No\u20394111 1111 1111 1111", "411111111111"), ("card \u20b94111111111111111", "4111111111111111"),
    ("6011000990139424x", "6011000990139424"), ("3530111333300000/JCB", "3530111333300000"),
    ("cc:371449635398431.", "371449635398431"), ("a5105105105105100b", "5105105105105100"),
    ("card 411111 1111111111", "4111111111"), ("card 41111111 11111111", "1111111111"),
    ("card (4111)(1111)(1111)(1111)", "411111111111")]
ODD_ACCOUNTS = [
    ("a/c.50100123456789", "50100123456789"), ("Account/50100123456789", "50100123456789"),
    ("account no.5010 0123 4567 89", "5010012345"),
    ("\u0916\u093e\u0924\u093e \u0928\u0902.50100123456789", "50100123456789"),
    ("A/c no_50100123456789", "50100123456789"), ("Ac.no.50100123456789 IFSC HDFC0001234", "50100123456789"),
    ("Acc#50100123456789", "50100123456789"), ("account number=918010012345678", "918010012345678"),
    ("A/C:50100123456789.", "50100123456789"), ("savings a/c no.-50100123456789", "50100123456789"),
    ("acct50100123456789", "50100123456789"), ("Beneficiary account no.123456789", "123456789"),
    ("from account no.50100123456789to 918010012345678", "918010012345678"),
    ("HDFC A/C.No.50100123456789", "50100123456789"), ("Credited to A/c50100123456789", "50100123456789"),
    ("a/c:-50100123456789", "50100123456789"), ("Loan a/c.no:12345678901", "12345678901"),
    ("khata no.12345678901", "12345678901"), ("account 50100123456789,918010012345678", "918010012345678"),
    ("your account (50100123456789)", "50100123456789"), ("Acct.No.: 50100123456789", "50100123456789"),
    ("bank account no 50100-1234-56789", "5010012345"), ("AccountNumber50100123456789", "50100123456789"),
    ("account_number:50100123456789", "50100123456789"), ("Account No\n50100123456789", "50100123456789")]
ODD_CVV = [
    "4111 1111 1111 1111 CVV 482", "Card 4111111111111111 CVC 482", "4111 1111 1111 1111 security code 482",
    "Visa 4111111111111111, exp 12/29, cvv 482", "cvv 482 card 4111 1111 1111 1111",
    "4111111111111111 cvv2: 482", "4111111111111111/12/29/482 cvv", "378282246310005 CID 4821",
    "AMEX 378282246310005 cvv is 4821", "card ending 1111 cvv 482", "Card xxxx 1111 CVV-482",
    "CVV=482 4111111111111111", "4111-1111-1111-1111 (CVV 482)", "4111 1111 1111 1111 cvv no. 482",
    "my card.png 4111111111111111 cvv482", "4111111111111111 Cvv # 482", "4111111111111111 cvc/cvv 482",
    "4111111111111111 cvv - 482", "4111111111111111 | cvv | 482", "4111111111111111 CVV\xa0482"]
ORDINARY = [
    "1,234,567,890 views", "SBN 978-0-306-40615-7", "2026-12-22 10:15:30", "\u20b91,50,00,000 in all",
    "Rs 12,34,567.89", "2019 2020 2021 2022", "Order 405-1234567-1234560", "22.12.2026 to 24.12.2026",
    "v1.2.3.4.5.6.7.8.9.10", "192.168.100.200", "Pi is 3.14159265358979", "call +91 98765 43210",
    "Helpline 1800-123-4567", "10:15 11:15 12:15 13:15", "PNR 2345678901", "Tracking 1234567890123",
    "Version 2026.1222.1015.3", "9,999.00 12,999.00 25%", "Population 1.4 billion in 2024", "ID 123456789",
    "IMG_20241222_153000.jpg", "0.4444444444444444", "https://x.example/p/1234567890123", "Rs.1,23,456",
    "Rs 4,999.00", "call 9876543210 now", "+1 415 555 2671", "2024-12-22T10:15:30", "v10.0.22631.4460",
    "EAN 8901030865275", "1080p 60fps 2160p", "10,000,000,000 rows", "Mar 2024 - Apr 2025 - 2026",
    "1.23456789012e10", "Lat 18.520430, 73.856743", "account since 2019", "Room 4111",
    "Order #407-9876543-1234567", "12:30:45.123456", "$1,234,567,890.12"]


class Titles(unittest.TestCase):
    def test_hidden(self):
        for title, app, url, secret in (
                (GMAIL, "brave.exe", "", "482913"),
                (GMAIL, "brave.exe", "gmail", "482913"),
                ("G-771204 is your Google verification code", "", "", "771204"),
                ("Asha: 7734 for the locker", "phoneexperiencehost.exe", "", "7734"),
                ("(3) Kabir: 90417, the back door - WhatsApp", "msedge.exe", "", "90417"),
                ("Kabir: K7X92Q opens it", "WhatsApp.exe", "", "K7X92Q"),
                ("New notification from Bank: 661204", "shellexperiencehost.exe", "", "661204"),
                ("New notification 661204", "explorer.exe", "", "661204"),
                ("Sign in with 551 204", "brave.exe", "", "551 204"),
                ("Welcome 551204", "brave.exe", "https://accounts.google.com/signin/x?y=1", "551204"),
                ("30655 from Asha", "chrome.exe", "https://messages.google.com/web/c/1", "30655"),
                ("password: hunter2zebra - Notepad", "notepad.exe", "", "hunter2zebra"),
                ("Card 4111 1111 1111 1111.txt - Notepad", "notepad.exe", "", "4111 1111"),
                ("a/c 50100234567890 - Excel", "excel.exe", "", "50100234567890")):
            with self.subTest(title):
                self.assertNotIn(secret, titlemask.shown(title, app, url))

    def test_a_number_right_after_a_dot(self):
        """"no.4111..." without a space is the same number as with one; a dot after a digit is a decimal."""
        for title, secret in (
                ("Card no.5555555555554444 - Notepad", "5555555555554444"),
                ("Debit card No.5555 5555 5555 4444.pdf - Word", "5555 5555 5555"),
                ("A/c no.50100234567890 - Excel", "50100234567890"), ("Acct.50100234567890", "50100234567890")):
            with self.subTest(title):
                got = titlemask.shown(title, "notepad.exe")
                self.assertNotIn(secret, got)
                self.assertIn("ending", got)
        self.assertNotIn("50100234567890", titlemask.mask("no.50100234567890 is yours", True, True))
        for title in ("Chapter no.12 - Word", "Order no.40312345678901 - Amazon", "Backup v.20261222103015.zip",
                      "Total 12345.50 - Excel"):
            self.assertEqual(titlemask.shown(title, "excel.exe"), title)

    def test_the_cvv_after_a_card_number(self):
        for title in ("4111 1111 1111 1111 CVV 482 - Notepad", "Card 4111 1111 1111 1111, cvv: 482",
                      "4111111111111111 CVV482", "card 4111 1111 1111 1111 security code 482"):
            with self.subTest(title):
                got = titlemask.shown(title, "notepad.exe")
                self.assertNotIn("482", got)
                self.assertIn("card number ending 1111", got)     # the mark itself is left alone
                self.assertNotIn("482", titlemask.mask(title, True, True))

    def test_a_number_glued_to_other_things(self):
        for t in ("Your card,4111111111111111,is ready", "card4111111111111111", "cardno4111111111111111",
                  "v4111111111111111", "4111111111111111expires 12/29", "4111111111111111x",
                  "card_4111111111111111_front", "no. 4111 \u2013 1111 \u2013 1111 \u2013 1111", "4111  1111  1111  1111",
                  "card \u20b94111111111111111", "card 411111 1111111111", "card 41111111 11111111",
                  "card (4111)(1111)(1111)(1111)", "card 4111:1111:1111:1111"):
            out = titlemask.mask(t)
            self.assertIn("[card number ending 1111]", out, t)
            self.assertNotIn("4111", out, t)
        for t in ("acct50100123456789", "Credited to A/c50100123456789", "AccountNumber50100123456789",
                  "account 50100123456789,918010012345678", "from account no.50100123456789 to 918010012345678"):
            out = titlemask.mask(t)
            self.assertNotRegex(out, r"\d{5}", t)
            self.assertIn("6789]", out, t)
        for t in ("4111111111111111/12/29/482 cvv", "4111111111111111 CID 482", "Card xxxx 1111 CVV-482",
                  "4111111111111111 Cvv # 482"):
            self.assertNotIn("482", titlemask.mask(t), t)

    def test_odd_spellings(self):
        def digits(t):
            return "".join(c for c in t if c.isdigit())
        for private in (False, True):
            for t, n in ODD_CARDS + ODD_ACCOUNTS:
                self.assertNotIn(n, digits(titlemask.mask(t, private)), t)
            for t in ODD_CVV:
                self.assertNotRegex(titlemask.mask(t, private), r"(?<!\d)4821?(?!\d)", t)
        self.assertEqual(len(ORDINARY), 40)
        for t in ORDINARY:
            self.assertEqual(titlemask.mask(t), t)

    def test_a_card_written_out_with_one_sign_between(self):
        """Hidden on any page, without a card word, when the digits pass the card check."""
        for t in ("4111, 1111, 1111, 1111", "4111,1111,1111,1111 exp 12/29", "4111\u00b71111\u00b71111\u00b71111",
                  "4111 \u2022 1111 \u2022 1111 \u2022 1111", "4111:1111:1111:1111", "4111; 1111; 1111; 1111",
                  "no 4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 ok"):
            for private in (False, True):
                out = titlemask.mask(t, private)
                self.assertIn("[card number ending 1111]", out, t)
                self.assertNotIn("4111", out.replace(" ", ""), t)
        self.assertIn("ending 0005]", titlemask.mask("3782, 822463, 10005"))
        two = titlemask.mask("4111, 1111, 1111, 1111, 5555, 5555, 5555, 4444")
        self.assertEqual(two, "[card number ending 1111], [card number ending 4444]")
        for t in ("4111, 1111, 1111, 1112", "4111:1111:1111:1112", "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 2",      # no card's
                  "4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1", "4111, 1111, 1111, 1111, 5555",                    # a longer row
                  "4201, 4202, 4203, 4204", "\u20b94111, 1111, 1111, 1111"):                                # rooms, prices
            self.assertEqual(titlemask.mask(t), t)

    def test_250_ordinary_lines(self):
        """Dates, times, phones, scores, prices, lists. Two were hidden before too: an IMEI passes the card
        check by design, and a parcel number in fours can."""
        lines = Path(__file__).with_name("ordinary_numbers.txt").read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 250)
        hidden = [t for t in lines if titlemask.mask(t) != t]
        self.assertEqual([t.split()[0] for t in hidden], ["Tracking", "IMEI"], hidden)

    def test_ordinary_numbers_stay(self):
        for t in ("pi 3.14159265358979", "12,34,56,789", "1,234,567,890,123", "IMG20261222101530.jpg",
                  "9:30, 10:30, 11:30, 12:30", "1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16",
                  "2026-12-22 10:15:30 to 2026-12-23 11:15:30", "order 40312345678901", "192.168.1.1:8080",
                  "card ending 1111, 1200 points", "2023 2024 2025 2026"):
            self.assertEqual(titlemask.mask(t), t)

    def test_the_rest_stays_to_the_letter(self):
        for title, app, url in (
                ("Inbox (4) - Gmail", "brave.exe", "gmail"), ("(12) WhatsApp", "brave.exe", "whatsapp"),
                ("Your order 48291 has shipped - Gmail", "brave.exe", ""),
                ("Lunch at 12:30, table for 1200 rupees - Slack", "slack.exe", ""),
                ("Best of 1998  |  Lo-fi\u00a02027 - YouTube", "brave.exe", "youtube"),
                ("Signal vs WhatsApp 2027 - YouTube", "brave.exe", ""),
                ("Letter to the teams 2027.docx - Word", "winword.exe", ""),
                ("main.py - app - Visual Studio Code", "code.exe", ""), ("Photo 482913.jpg - Photos", "photos.exe", ""),
                ("\u0928\u092e\u0938\u094d\u0924\u0947 2027 - Notepad", "notepad.exe", ""), ("Kill Bill Vol. 2 (2004)", "vlc.exe", "")):
            with self.subTest(title):
                self.assertEqual(titlemask.shown(title, app, url), title)
        self.assertEqual(titlemask.shown(None), "")

    def test_no_title_when_the_check_fails(self):
        with mock.patch.object(titlemask, "_safe", side_effect=RuntimeError(GMAIL)), \
                self.assertLogs("jarvis.titlemask", "WARNING") as got:
            self.assertEqual(titlemask.shown(GMAIL, "brave.exe"), titlemask.GONE)
        self.assertNotIn("482913", "\n".join(got.output))

    def test_a_line_of_jarvis_own(self):
        self.assertNotIn("482913", titlemask.line(f'Close the "{GMAIL}" tab in Brave?'))
        for same in ("Volume 40% (was 55%)", "Timer 4500 seconds", "failed: no tab 1234", "done: Playing 1998"):
            self.assertEqual(titlemask.line(same), same)


class Wiring(unittest.TestCase):
    SECRETS = ("482913", "7734", "90417", "hunter2zebra")

    def clean(self, *texts):
        for t in texts:
            for s in self.SECRETS:
                self.assertNotIn(s, str(t))

    def pc(self):
        w = FakeWin(100)
        tabs = [entry(w, GMAIL, (1, 1), site="gmail", showing=True),
                entry(w, "A very long page name of a mail about nothing much, code 482913 - Gmail", (1, 2), site="gmail"),
                entry(w, "Lo-fi 1998 - YouTube", (1, 3), site="youtube")]
        w.Name = GMAIL + " - Brave"
        wc = FakeWorld(tabs, fg=100)
        wc.add_app(100, 7, "brave.exe", w.Name)
        wc.add_app(300, 8, "phoneexperiencehost.exe", "Asha: 7734 for the locker")
        wc.add_app(400, 9, "applicationframehost.exe", "WhatsApp: 90417 for the door")
        wc.add_app(500, 10, "notepad.exe", "password: hunter2zebra - Notepad")
        return wc, FakeLS(wc)

    def test_the_block_for_claude(self):
        livestate.forget()
        self.addCleanup(livestate.forget)
        wc, ls = self.pc()
        snap = livestate.snapshot(ls, budget_s=2)
        text = snap.text()
        self.clean(text)
        for part in ("is your code - Gmail", "Asha:", "Lo-fi 1998 - YouTube", "WhatsApp:"):
            self.assertIn(part, text)
        self.assertEqual(snap.tabs[0].title, GMAIL)               # his words meet the real one

    def test_the_block_is_the_same_without_secrets(self):
        tab = livestate.Tab("t1", "Lo-fi 1998 - YouTube", "youtube", True, True, "w1", 1, 1)
        win = livestate.Window("w1", "Word", "winword.exe", "Plan 2027.docx - Word", 2, False, True, 1, 1)
        self.assertEqual(livestate._tab_line(tab), 't1 "Lo-fi 1998 - YouTube" (youtube, showing, playing)')
        self.assertEqual(livestate._win_line(win), 'w1 Word "Plan 2027.docx - Word" (screen 2, in front)')

    def test_the_log_of_tabs(self):
        wc, ls = self.pc()
        hit = wc.tabs()[0]
        with self.assertLogs("jarvis", "DEBUG") as got:
            logging.getLogger("jarvis").debug("start")
            said = wincontrol._close_tab_now(hit, wc)
        self.assertIn(GMAIL, said)                               # his own box
        self.clean(*got.output)
        self.clean(livestate._log_title(hit), wincontrol._log_title(hit))

    def test_the_screen_agent(self):
        a = agent.ScreenTask.__new__(agent.ScreenTask)
        a._secrets = {}                                  # no password typed for this job
        a.goal, a.hwnd, a._url_now, a.grants = "look", 5, "", []
        a.switch_max, a.act = 0, True
        titles = {5: "Asha: 7734 for the locker", 6: GMAIL + " - Brave"}
        a.d = SimpleNamespace(title=titles.get, exe=lambda h: {5: "whatsapp.exe", 6: "brave.exe"}[h],
                              focused=lambda: None)
        self.clean(a._title_shown(5), a._title_shown(6), a._app_name())
        self.assertIn("Asha", a._app_name())
        with mock.patch.object(a, "_has", return_value=False), mock.patch.object(a, "_deleting", return_value=False):
            text = a._intro("look")
        self.clean(text)
        self.assertIn("Window: Asha: ", text)

    def test_recent_commands(self):
        with tempfile.TemporaryDirectory() as d:
            m = memory.Memory(path=Path(d) / "memory.json")
            m.note("close that", f'asked to confirm: Close the "{GMAIL}" tab in Brave?')
            m.note("louder", "Volume 40% (was 55%)")
            text = m.as_prompt()
        self.clean(text)
        self.assertIn("-> Volume 40% (was 55%)", text)

    def test_a_summary(self):
        sent = {}
        client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: sent.update(kw) or (_ for _ in ()).throw(
            RuntimeError("enough"))))
        with mock.patch.object(summarize, "_get_client", return_value=client):
            for title in (GMAIL, "Plan 2027"):
                try:
                    summarize.ask_claude("summary", [{"label": "Page", "title": title, "url": "https://a.in/b", "text": "x"}])
                except Exception:
                    pass
                self.clean(json.dumps(sent["messages"]))
        self.assertIn("Title: Plan 2027\\nAddress: https://a.in/b\\nx", json.dumps(sent["messages"]))


class History(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(history, "FILE", Path(self.tmp.name) / "history.jsonl")
        p.start()
        self.addCleanup(p.stop)
        self.world = HistoryWorld()
        history.enable({}, name=lambda hwnd: "x", front=self.world.front, url=self.world.url, media=self.world.media,
                       path=self.world.path)
        self.addCleanup(history.disable)

    def test_what_is_stored(self):
        r = history.Recorder()
        self.world.show("brave.exe", "482913 is your verification code - Kiranakart - Brave", "kiranakart.in/a", hwnd=5)
        r.step()
        self.world.show("notepad.exe", "password: hunter2zebra - Notepad", hwnd=6)
        r.step()
        self.world.show("brave.exe", "Cooking rice 1998 - YouTube - Brave", "youtube.com/watch?v=r1", hwnd=5)
        r.step()
        raw = history.FILE.read_text(encoding="utf-8")
        self.assertNotIn("482913", raw)
        self.assertNotIn("hunter2zebra", raw)
        self.assertIn("Kiranakart", raw)
        self.assertIn("Cooking rice 1998 - YouTube", raw)

    def test_old_lines_to_claude(self):
        asked = []

        def create(**kw):
            asked.append(kw["messages"][0]["content"])
            return SimpleNamespace(content=[SimpleNamespace(text="1")], usage=None)
        client = SimpleNamespace(messages=SimpleNamespace(create=create))
        now = time.time()
        cands = [{"title": t, "app": "brave.exe", "url": "a.in", "path": "", "artist": "", "src": "window", "kind": "page",
                  "first": now, "last": now, "score": 1.0} for t in (GMAIL, "Cooking rice 1998")]
        with mock.patch.object(history, "_picker_client", return_value=client), \
                mock.patch.object(history, "_paused", return_value=False), mock.patch.object(history, "_charge"):
            history.pick("open that page", cands, now)
        self.assertEqual(len(asked), 1)
        self.assertNotIn("482913", asked[0])
        self.assertIn("2. Cooking rice 1998 (", asked[0])


class SecondTry(unittest.TestCase):
    def test_a_failure_that_names_a_tab_carries_no_code_to_claude(self):
        from jarvis import second_try
        failed = RuntimeError(f"I couldn't close {GMAIL}")
        failed.tried = [f"close the tab {GMAIL}"]
        text = second_try.build_prompt("close the mail tab", "close_tab", {}, failed)
        self.assertNotIn("482913", text)
        self.assertIn("I couldn't close", text)
        plain = second_try.build_prompt("x", "y", {}, RuntimeError("No video called lofi beats"))
        self.assertIn("No video called lofi beats", plain)


class YourCode(unittest.TestCase):
    def test_your_code_is_hidden_when_the_app_is_not_known(self):
        for text in ("Your code is 482913", "your Google code: 482 913", "aapka code 4821 hai",
                     "Your Kosh Bank code is 482913 - Messages"):
            for shown in (titlemask.shown(text), titlemask.line(text)):
                self.assertIn("[code hidden]", shown, text)
                self.assertNotIn("913", shown)

    def test_other_codes_stay(self):
        for text in ("Your pin code is 400076", "Your promo code 2026", "Your area code: 0804", "Your code review 2026",
                     "Source code 20261222", "Your code has 1200 lines", "Your code is 1,200 lines long"):
            self.assertEqual(titlemask.line(text), text)


class HisOwnWords(unittest.TestCase):
    """What he says out loud, as the command log keeps it."""
    SECRET = ("the gate code is 739204", "the code for the cycle stand is 7392", "my card number is 4111 1111 1111 1111",
              "the hostel wifi password is purple kettle six", "my pin code is 7392", "the bag's combination is 7 3 9 2",
              "text Riya the otp is 739204", "mera locker code 7392 hai", "my pin is seven three nine two",
              "\u0932\u0949\u0915\u0930 \u0915\u093e \u0915\u094b\u0921 7392 \u0939\u0948")
    PLAIN = ("the pin code is 411001", "Pune, PIN 411001", "the error code is 404", "the promo code is 73920", "the dress code is black",
             "the wifi password is wrong", "password is required here", "where is the password for the wifi", "set a timer for 12 minutes",
             "call 98765 43210", "open vs code 2024", "my flat is 1204", "remind me at 7 to check the code", "play song 1942",
             "my code has 1200 lines", "one two three four testing", "order number 739204", "pin this tab")

    def test_a_secret_is_taken_out_and_the_words_round_it_stay(self):
        for text in self.SECRET:
            got = titlemask.said(text)
            self.assertRegex(got, r"\[(?:.*hidden|card number ending 1111)\]", text)
            for part in ("7392", "4111", "kettle", "7 3 9", "three nine"):
                self.assertNotIn(part, got)
            self.assertTrue(got.startswith(text.split()[0]), got)

    def test_everything_else_stays_to_the_letter(self):
        for text in self.PLAIN:
            self.assertEqual(titlemask.said(text), text)
            self.assertFalse(titlemask.secret(text), text)

    def test_a_code_in_number_words_and_a_tax_number(self):
        """Sixth attack, point 8: Hindi number words in both letters, a code without an "is", a PAN."""
        def hindi(x):
            return x.encode().decode("unicode_escape")
        for text, left in (("mera pin saat teen nau do hai", "mera pin [code hidden] hai"),
                           ("code seven three nine two zero four likho", "code [code hidden] likho"),
                           ("gate ka code paanch chhe chaar ek hai", "gate ka code [code hidden] hai"),
                           ("saat teen nau do mera pin hai", "[code hidden] mera pin hai"),
                           ("my locker pin is forty two seventeen nine", "my locker pin is [code hidden]"),
                           ("mera PAN KLMPR7392Q hai", "mera PAN [number hidden] hai"), ("type KLMPR7392Q here", "type [number hidden] here"),
                           ("my pan number is k l m p r 7 3 9 2 q", "my pan number is [number hidden]"),
                           (hindi(r"\u092e\u0947\u0930\u093e \u092a\u093f\u0928 \u0938\u093e\u0924 \u0924\u0940\u0928 \u0928\u094c \u0926\u094b \u0939\u0948"),
                            hindi(r"\u092e\u0947\u0930\u093e \u092a\u093f\u0928 [code hidden] \u0939\u0948"))):
            self.assertEqual(titlemask.said(text), left)
            self.assertTrue(titlemask.secret(text), text)
        for text in ("play ek do teen from tezaab", "teen chaar gaane chala do", "ek timer do minute ka laga do", "do teen tabs band karo",
                     "is code ko do teen baar chalao", "error code four zero four", "promo code one two three four", "mera pan card kahan hai",
                     "ten twenty thirty forty is my playlist name", "password do baar likho", "play pan india movies 2024", "MH12AB4821 is my car",
                     hindi(r"\u090f\u0915 \u0926\u094b \u0924\u0940\u0928 \u091a\u093e\u0930 \u0917\u093e\u0928\u093e \u091a\u0932\u093e\u0913")):
            self.assertEqual(titlemask.said(text), text)

    def test_a_row_of_the_log(self):
        row = {"t": "2026-12-22 18:00:00", "audio": "20261222-739204", "heard": "remember the gate code is 7392 04", "ms": 7392,
               "args": {"kind": "fact", "text": "739204", "code": 739204, "n": 12}, "outcome": "Saved 739204", "tried": ["739204"]}
        got = titlemask.said(row)
        self.assertEqual((got["t"], got["audio"], got["ms"], got["args"]["n"]), (row["t"], row["audio"], 7392, 12))
        self.assertNotIn("739204", str([got["heard"], got["args"], got["outcome"], got["tried"]]))
        named = titlemask.said({"args": {"name": "gate code", "text": "7392"}})
        self.assertNotIn("7392", str(named))
        plain = {"heard": "volume 30", "args": {"level": 30, "name": "flat", "text": "1204"}, "ok": True, "x": None}
        self.assertEqual(titlemask.said(plain), plain)

    def test_the_app_writes_it_so(self):
        import json
        from jarvis import app
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "log.jsonl"
            j = SimpleNamespace(cfg={"commands": {"log": str(path)}})
            with mock.patch("jarvis.patterns.enabled", return_value=False), \
                    mock.patch("jarvis.selflearn.enabled", return_value=False):
                app.Jarvis._log_command(j, {"t": "x", "heard": "the gate code is 739204", "outcome": "ignored"})
                app.Jarvis._log_command(j, {"t": "x", "heard": "volume 30", "outcome": "30%"})
            one, two = map(json.loads, path.read_text(encoding="utf-8").splitlines())
        self.assertEqual((one["heard"], two["heard"]), ("the gate code is [code hidden]", "volume 30"))


class EveryFileWithHisWords(unittest.TestCase):
    """The other files under data/ that get what he said."""
    SAID, PLAIN = "the gate code is 739204", "play song 1942 on spotify"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_the_log_line_and_the_lines_after_it(self):
        f = titlemask.Lines("%(levelname)s %(message)s")

        def out(msg, *args, exc=None):
            return f.format(logging.LogRecord("jarvis", logging.INFO, "x", 1, msg, args, exc))
        self.assertEqual(out("heard %r in %.1f s", self.SAID, 1.25), "INFO heard 'the gate code is [code hidden]' in 1.2 s")
        self.assertNotIn("739204", out("typing %r", "739204"))
        self.assertNotIn("7392", out("remember %s", {"name": "locker code", "text": "7392"}))
        try:
            raise ValueError("no box for: my password is purplekettle")
        except ValueError:
            import sys
            line = out("it failed", exc=sys.exc_info())
        self.assertIn("ValueError: no box for: my password is [hidden]", line)
        for msg, args in (("heard %r", (self.PLAIN,)), ("volume %d%%", (30,)), ("no such code: exit code %d", (739205,)), ("100%", ())):
            self.assertEqual(out(msg, *args), "INFO " + (msg % args if args else msg))

    def test_the_apps_own_log_uses_it(self):
        from jarvis import app
        with mock.patch.object(app, "DATA_DIR", self.dir), mock.patch.object(app, "log") as log, \
                mock.patch.object(app.threading, "excepthook"), mock.patch.object(app.sys, "excepthook", SimpleNamespace(jarvis_log=True)):
            app._setup_logging()
            handler = log.addHandler.call_args[0][0]
            handler.close()
        self.assertIsInstance(handler.formatter, titlemask.Lines)
        self.assertEqual(handler.backupCount, 9)

    def test_the_voice_log_keeps_the_sound_and_no_row(self):
        import numpy as np
        from jarvis.voicelog import VoiceLog
        v = VoiceLog(self.dir, sync=True)
        for i, words in enumerate((self.SAID, self.PLAIN)):
            v.save(f"20261222-10000{i}-001", np.zeros(1600, np.float32), {"whisper": words, "scribe": "x", "heard": "x"})
        rows = (self.dir / "index.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(r)["whisper"] for r in rows], [self.PLAIN])
        self.assertEqual(len(list(self.dir.glob("*/*.wav"))), 2)

    def test_what_second_brain_is_fed(self):
        from jarvis import secondbrain as sb
        path = self.dir / "heard.jsonl"
        with mock.patch.object(sb, "enabled", return_value=True), mock.patch.object(sb, "is_running", return_value=True), \
                mock.patch.object(sb, "heard_file", return_value=path):
            for kind, words in (("heard", self.SAID), ("heard", self.PLAIN), ("note", self.SAID)):
                self.assertTrue(sb.tell(kind, words))
        got = [json.loads(x)["text"] for x in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(got, ["the gate code is [code hidden]", self.PLAIN, self.SAID])    # a note is his to keep

    def test_nothing_is_learned_from_half_a_line(self):
        from jarvis import habits, learnlocal, patterns, selflearn
        path = self.dir / "command_log.jsonl"
        rows = [titlemask.said({"t": "x", "heard": w, "tool": "media", "args": {}, "outcome": "done: x"}) for w in (self.SAID, self.PLAIN)]
        rows.append({"t": "x", "heard": "pair my phone", "outcome": "done: pairing code: [code hidden]"})
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        for read in (habits.read_jsonl, learnlocal._read_jsonl, patterns._rows):
            self.assertEqual([r["heard"] for r in read(path)], [self.PLAIN, "pair my phone"], read)
        line = "2026-12-22 10:00:00,000 INFO telegram {!r} -> media {{'action': 'next'}}\n"
        got = habits.telegram_rows([line.format("the gate code is [code hidden]"), line.format("next")])
        self.assertEqual([r["heard"] for r in got], ["next"])
        with mock.patch.object(selflearn, "_ON", True), mock.patch.object(selflearn, "_observe") as seen:
            for w in (self.SAID, self.PLAIN):
                selflearn.observe({"heard": w, "tool": "media"})
        self.assertEqual([c[0][0]["heard"] for c in seen.call_args_list], [self.PLAIN])


class IdentityNumbers(unittest.TestCase):
    def test_on_a_private_page_only(self):
        for text, last in (("PAN QWERT1234Z", "234Z"), ("Passport No. K7654321", "4321"), ("DL No MH12 20110012345", "2345")):
            self.assertIn(f"ending {last}]", titlemask.mask(text, private=True))
            self.assertEqual(titlemask.mask(text), text)
        for text in ("AY 2026-27, refund Rs 12,450", "IFSC KOSH0001234", "Room B1204"):
            self.assertEqual(titlemask.mask(text, private=True), text)


if __name__ == "__main__":
    unittest.main()
