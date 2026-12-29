"""Attack 8, F: today's own path inside control mode (Claude gives nothing, or a lane asked something) is no road
round the gate, the floor, the loss rule or the rule for pictures. Fakes only."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import unittest  # noqa: E402
import test_control_live as L  # noqa: E402
import test_control_talk as T  # noqa: E402
import test_control_world as tw  # noqa: E402
from jarvis import control_gate as gate, control_talk as ct, titlemask  # noqa: E402
from jarvis.control_parts import Said  # noqa: E402
from jarvis.tools import Confirm, Plan, Question  # noqa: E402


class Base(T.TalkBase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.app._answer_window = lambda *a: None
        self.tools.special["whatsapp"] = lambda args, ran: Plan(
            "send it", lambda: Confirm("Send it to Mom?", lambda: self.sent.append(1)))

    def until(self, test, what="it"):
        """A message in the box is left up for as long as it takes to read."""
        with mock.patch.object(L, "WAIT", 14):
            super().until(test, what)


class AfterALanesQuestion(Base):
    def ask(self, on_answer=None):
        lane, real = ct.Talk.local, self.app._run_plan
        self.begin()

        def local(s, text, alt):
            return ("open_app", {"name": "x"}) if text.lower().startswith("connect my head") else lane(s, text, alt)

        def run(plan, text, **kw):
            return Question("Which one: Sony, Boat?", on_answer) if text.lower() == "connect my headphones" else real(plan, text, **kw)
        for p in (mock.patch.object(ct.Talk, "local", local), mock.patch.object(self.app, "_run_plan", run)):
            p.start()
            self.addCleanup(p.stop)
        self.say("connect my headphones", wake=True)
        self.until(lambda: self.app._pending and self.app.control.session.asking(), "the question")
        self.idle()

    def confirm(self):
        self.ask(lambda text: Confirm("Send it to Mom?", lambda: self.sent.append(1)))
        self.say("the Sony")
        self.until(lambda: self.talk.permit.waits and self.app.control.session.asking(), "the question to allow")
        self.idle()
        self.assertEqual(self.sent, [])

    def test_one_allowed_is_enough(self):
        self.confirm()
        self.say("allowed")
        self.until(lambda: self.sent == [1], "the step he allowed")

    def test_a_no_is_a_no(self):
        self.confirm()
        self.say("no")
        self.idle()
        self.assertEqual(self.sent, [])


class TheDoor(Base):
    def test_a_confirmed_step_of_todays_path_passes_it(self):
        self.begin()
        seen, real = [], type(self.app.control).door

        def door(c, done, cancel, do):
            seen.append(done.step.line)
            return real(c, done, cancel, do)
        c = Confirm("Forget your saved x password?", lambda: self.sent.append(1))
        with mock.patch.object(type(self.app.control), "door", door):
            self.app._run_confirmed("allowed, allowed", "forget it", c, {}, {"control": []})
            self.assertEqual((seen, self.sent), (["Forget your saved x password?"], [1]))
            self.app._run_confirmed("allowed, allowed", "forget it", c, {}, {})      # normal Jarvis: as ever
        self.assertEqual((len(seen), self.sent), (1, [1, 1]))


class TheTable(unittest.TestCase):
    def test_closing_goes_through_the_loss_rule(self):
        for name, args in (("close_thing", {}), ("window_ctl", {"op": "close"}), ("browser", {"op": "close"})):
            self.assertEqual(gate.tool(name, args), gate.Use("close"), name)

class MovieTime(Base):
    def test_allowed_in_the_order_covers_his_routine(self):
        said = Said("movie time, allowed", allowed=True)
        got = ct.Old._allowed_all("routine", {"op": "run", "name": "movie time"}, said)
        self.assertTrue(got.get("pre_allowed"))
        for other in (Said("movie time"), Said("do that thing, allowed", allowed=True),
                      Said("movie time, allowed", allowed=True, unsure=True)):
            self.assertNotIn("pre_allowed", ct.Old._allowed_all("routine", {"op": "run", "name": "movie time"}, other))
        self.assertNotIn("pre_allowed", ct.Old._allowed_all("routine", {"op": "delete", "name": "movie time"}, said))

class HeadingsByTheirWords(unittest.TestCase):
    """A sheet's column is hidden by the words in its heading, however the heading goes on."""
    SECRET = {"pass": ("Passwords", "Password / PIN", "User ID / Password", "Net banking password", "Password 2", "Password1", "Password 2026",
                       "Password (new one, changed after the breach in May)", "login_password", "Password hint", "Wifi pass", "ID & Password",
                       "\u092a\u093e\u0938\u0935\u0930\u094d\u0921", "\u0928\u092f\u093e \u092a\u093e\u0938\u0935\u0930\u094d\u0921", "HDFC \u092a\u093e\u0938\u0935\u0930\u094d\u0921", "Naya password"),
              "code": ("PIN no", "PIN No.", "PIN number", "PIN1", "UPI PIN", "UPI PIN (HDFC)", "CVV no", "CVV2", "ATM card PIN", "MPIN / TPIN",
                       "\u090f\u091f\u0940\u090f\u092e \u092a\u093f\u0928", "ATM \u092a\u093f\u0928", "Account no / PIN"),
              "account": ("Acc no", "A/c number", "A/C No.", "Card no.", "Debit card no", "Bank account", "HDFC account number",
                          "\u0916\u093e\u0924\u093e \u0928\u0902\u092c\u0930", "Khata number", "\u0915\u093e\u0930\u094d\u0921 \u0928\u0902\u092c\u0930")}
    PLAIN = ("PIN code", "Pincode", "Pin Code (city)", "City PIN", "\u092a\u093f\u0928 \u0915\u094b\u0921", "Account manager", "Account name", "Account holder name",
             "Account type", "Account balance", "Card type", "Loan amount", "Pass %", "Pass/Fail", "Boarding pass", "Passenger", "Passport expiry",
             "Password last changed", "Password reset", "Password expiry date", "Promo code", "Code name", "Cost", "Opinion", "Pinterest", "Spinning",
             "Accounting", "Cardamom", "Compass", "Product code", "Status", "Phone number", "Order no", "\u0916\u093e\u0924\u093e \u0927\u093e\u0930\u0915",
             "\u0928\u093e\u092e", "I forgot my password", "Password: Rosewood@99", "PIN 4821")

    def sheet(self, *rows):
        return titlemask.mask("\n".join(" | ".join(f"{'ABC'[c]}{r}: {v}" for c, v in enumerate(row)) for r, row in enumerate(rows, 1)))

    def test_each(self):
        for kind, heads in (*self.SECRET.items(), ("", self.PLAIN)):
            for h in heads:
                with self.subTest(h):
                    self.assertEqual(titlemask.head_kind(h), kind)

    def test_in_a_sheet_and_a_table(self):
        for kind, heads in self.SECRET.items():
            secret = {"pass": "Rosewood", "code": "4821", "account": "50100234567891"}[kind]
            for h in heads:
                with self.subTest(h):
                    self.assertNotIn(secret, self.sheet(("Site", h), ("HDFC", secret)))
                    self.assertNotIn(secret, titlemask.mask(f"Site | {h}\nHDFC | {secret}"))
                    self.assertIn("HDFC", self.sheet(("Site", h), ("HDFC", secret)))

    def test_what_stands_below_an_ordinary_one_shows(self):
        for h in ("PIN code", "Account manager", "Account name", "Pass %", "Password reset", "Card type", "Loan amount"):
            for v in ("560001", "Falcon", "12500"):
                with self.subTest(h, v=v):
                    self.assertIn(v, self.sheet(("Site", h), ("HDFC", v)))

    def test_a_password_that_looks_like_a_heading(self):
        text = self.sheet(("Site", "Password"), ("HDFC", "Password1"), ("SBI", "pass@123"), ("Axis", "Rosewood"))
        for v in ("Password1", "pass@123", "Rosewood"):
            self.assertNotIn(v, text)


class UndoOfWhatCantBeRead(tw.Base):
    def undo(self, name, holds, used):
        self.make({"windows": []})
        r = self.do("open", {"items": [{"kind": "app", "name": name}]}, "open " + name)
        self.pc.used, self.pc.holds[self.pc.windows[0].hwnd] = (5000.0 if used else 0.0, False), holds
        return r.undo()

    def test_the_real_reading(self):
        from jarvis import control_pc, control_see as see
        for exe, boxes, blind in (("game.exe", [], True), ("mspaint.exe", ["Zoom\n100"], True), ("notepad.exe", [""], False),
                                  ("notepad.exe", ["Text\nmine"], False), ("explorer.exe", [], False), ("brave.exe", [], False)):
            with self.subTest(exe, boxes=boxes), mock.patch.object(control_pc, "_ready"), \
                    mock.patch.object(see.Screen, "window", lambda *_: see.Front(7, exe, "Docs", False, (0, 0, 9, 9))), \
                    mock.patch.object(see.Screen, "address", lambda *_: "a.com"), mock.patch.object(see.Screen, "written", lambda *_, **k: boxes):
                got = control_pc.PC().inside(control_pc.Win(7, 1, exe, "x", "Docs"))
                self.assertEqual((got["blind"], len(got["texts"])), (blind, sum(map(bool, boxes))))


if __name__ == "__main__":
    unittest.main()
