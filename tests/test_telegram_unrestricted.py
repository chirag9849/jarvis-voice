"""`[telegram_link] unrestricted` (design note: "give Telegram fully unrestricted access,
like even passwords and all it can type if I want to type it. If I'm typing something on
Telegram, it just means I'm doing it"). Fakes only: no real windows, mouse, keys, Telegram
network, tokens, data/ files or Claude calls. Every password and number here is made up."""
import logging
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import agent, apphooks, redact, tools, typer
from jarvis import telegram_link as tg
from tests import test_telegram_full as full
from tests.test_telegram_full import (HWND, FakeClient, FakeDesktop, FakeTask, MiniWorld, block,
                                      click, text)

setUpModule, tearDownModule = full.setUpModule, full.tearDownModule
CARD = "4111 1111 1111 1111"
NO = agent.HARD_MSG


def edit(name, password=False):
    return {"type": "EditControl", "name": name, "password": password, "hwnd": 100,
            "rect": (10, 10, 300, 40), "enabled": True}


def types(t, i=1):
    return block("tool_use", id=f"t{i}", name="type", toolset_name="computer", input={"text": t})


class Base(full.HooksBase):
    on = True

    def setUp(self):
        super().setUp()
        p = mock.patch.object(apphooks.AppHooks, "_no_limits", staticmethod(lambda: self.on))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(typer.disable)
        p = mock.patch.object(typer, "_on", True)
        p.start()
        self.addCleanup(p.stop)

    def say(self, words, decided=("screen_task", {"goal": "x"}), result="Done.", **kw):
        h, app, seen = self.hooks(decided, result)
        typed = []
        run = app._run_decided.side_effect

        def note(*a, **k):
            typed.append(app.tools.typed)
            return run(*a, **k)
        app._run_decided.side_effect = note
        with self.assertLogs("jarvis", level="DEBUG") as cm:
            logging.getLogger("jarvis").debug("start")
            out = h.run_command(words, "telegram", **kw)
        self.out, self.app, self.seen, self.h, self.typed = out, app, seen, h, typed
        self.logs = "\n".join(cm.output)
        return out


class EveryKindRunsTest(Base):
    KINDS = ("pay the electricity bill", "order a pizza on swiggy", "send 500 to Rohan on gpay",
             "change my netflix password", "turn off the firewall", "post hello on twitter",
             "call Mom on whatsapp", "block Rohan on whatsapp", "delete this photo",
             "delete my google account", "install zoom", "tell Mom the pin is 48213",
             "reply to the mail from Rohan saying ok")

    def test_each_kind_runs_with_no_question(self):
        for words in self.KINDS:
            self.assertEqual(self.say(words, ("screen_task", {"goal": words})), "Done.", words)
            self.assertEqual(len(self.seen), 1, words)
            self.assertIsNone(self.h._pending_delete, words)

    def test_the_brains_refusal_becomes_a_screen_task(self):
        for said in (NO, "I can't make calls."):
            self.say("call Mom on whatsapp", ("answer", {"text": said}))
            self.assertEqual((self.seen[0]["name"], self.seen[0]["args"]),
                             ("screen_task", {"goal": "call Mom on whatsapp"}), said)

    def test_a_fixed_actions_refusal_goes_on_screen(self):
        def run(name, args, _):
            return typer.Restricted("never") if name == "labels" else "Deleted."
        self.assertEqual(self.say("click Delete", ("labels", {"op": "click"}), run), "Deleted.")

    def test_pc_power_runs_at_once(self):
        with mock.patch.object(apphooks, "_power_cmd", return_value=True) as cmd:
            self.assertIn("Restarting", self.say("restart the pc"))
            self.assertIn("Shutting down", self.say("shut down my pc"))
            fixed = ("answer", {"text": "I can't turn off the computer, only myself."})
            self.assertIn("Shutting down", self.say("shut down the pc right away", fixed))
            self.assertEqual([c.args[0] for c in cmd.call_args_list],
                             ["restart", "shutdown", "shutdown"])
            for later in ("shut down the pc in 10 minutes", "save it and shut down the pc"):
                self.assertEqual(self.say(later, fixed), apphooks.POWER_ALONE)
            self.assertEqual(cmd.call_count, 3)

    def test_a_password_is_never_kept_in_the_notes(self):
        out = self.say("remember my wifi password is Zebra9!x", ("answer", {"text": NO}))
        self.assertEqual(self.seen[0]["args"], {"text": apphooks.KEEP_PW})
        self.assertNotIn("Zebra9", out + self.logs)


class UnchangedTest(Base):
    def test_voice_note_and_tap_keep_the_old_rules(self):
        for kw in ({"heard": True}, {"tapped": True}):
            self.assertEqual(self.say("pay the electricity bill", **kw), apphooks.PHONE_NEVER)
            self.assertIn("allowed, allowed", self.say("delete this photo", **kw))
            self.assertIn("allowed, allowed", self.say("restart the pc", **kw))
            self.assertEqual(self.seen, [])
            self.say("pause", ("media", {}), **kw)
            self.assertEqual(self.typed, [None])
        self.assertEqual(self.say("type my password Zebra9!x", heard=True), apphooks.VOICE_PW)

    def test_a_typed_ok_for_a_heard_delete_keeps_the_old_rules(self):
        h, app, _ = self.hooks(("screen_task", {"goal": "x"}))
        h.run_command("delete this photo", "telegram", heard=True)
        got = []
        app._run_decided.side_effect = lambda *a, **k: got.append(app.tools.typed) or "ok"
        h.run_command("allowed, allowed", "telegram")
        self.assertEqual(got, [None])

    def test_setting_off(self):
        self.on = False
        self.assertEqual(self.say("pay the electricity bill"), apphooks.PHONE_NEVER)
        self.assertEqual(self.say(f"type {CARD}"), apphooks.CARD_NO)
        self.assertEqual(self.say("type my password ab"), apphooks.PW_SHORT)
        self.assertIn("allowed, allowed", self.say("delete this photo"))
        self.say("pause", ("media", {}))
        self.assertEqual(self.typed, [None])


class FlagsTest(Base):
    def test_put_back_after_an_exception(self):
        h, app, _ = self.hooks()
        app._run_decided.side_effect = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            h.run_command("pay the bill", "telegram")
        self.assertIsNone(app.tools.typed)
        self.assertFalse(app.tools.remote or app.tools.delete_allowed)
        self.assertFalse(h._unrestricted())
        self.assertFalse(app._busy.locked())
        self.assertIsNone(tools.Tools.typed)


class SecretsTest(Base):
    SHAPES = {"type my password sunshine": "sunshine", "type my password Zebra9!x.": "Zebra9!x.",
              "type my password correct horse battery": "correct horse battery",
              "type my password ab": "ab", "my password is Zebra9!x": "Zebra9!x",
              "enter my netflix password sunshine": "sunshine", "type my cvv 123": "123",
              f"type my card number {CARD}": CARD, "type the code 482913": "482913",
              "type Zebra9!x in the password box": "Zebra9!x"}

    def test_a_password_goes_to_the_typer_without_claude(self):
        for words, value in self.SHAPES.items():
            out = self.say(words)
            self.app._decide_words.assert_not_called()           # nothing asked of the brain
            self.assertEqual((self.seen[0]["name"], self.seen[0]["args"]["text"]),
                             ("type_text", value), words)
            self.assertNotRegex(out + self.logs + str(self.h.last_remote),
                                rf"(?<!\w){value}(?!\w)")

    def test_saved_password_words_are_not_a_value(self):
        for words in ("type my password", "type my netflix password", "type my password here",
                      "type my password is not working", "type hello world"):
            self.assertIsNone(typer.free_secret(words), words)

    def test_claude_sees_a_stand_in_and_the_pc_the_value(self):
        words = "log in to netflix with my password Zebra9!x"
        self.say(words, ("screen_task", {"goal": "log in to netflix with password SECRET1"}),
                 result='Typed SECRET1 and Zebra9!x')
        self.assertEqual(self.app._decide_words.call_args.args,
                         ("log in to netflix with my password SECRET1",))
        self.assertIn("SECRET1", self.seen[0]["args"]["goal"])
        self.assertEqual(self.typed[0].secrets, {"SECRET1": "Zebra9!x"})
        self.assertNotIn("Zebra9", self.out + self.logs + str(self.h.last_remote)
                         + repr(self.typed[0]))
        self.assertNotIn("SECRET1", self.out)
        self.say("email a@b.com that the wifi password is Zebra9!x",
                 ("email_draft", {"to": "a@b.com", "body": "The wifi password is SECRET1"}))
        self.assertEqual(self.seen[0]["args"]["body"], "The wifi password is Zebra9!x")
        self.assertNotIn("Zebra9", self.logs + str(self.h.last_remote))


class TyperTest(Base):
    def type(self, words, focus, enter_events=(), **world):
        w = MiniWorld(focus, **world)
        t = SimpleNamespace(screen_allowed=True, secrets_allowed=True, heard=words,
                            typed=apphooks.AppHooks._typed_words(words),
                            _screen_ready=lambda: True, _run_screen=mock.Mock(return_value="on it"))
        typer.enable({"focus_wait_s": 0.0, "check_s": 0.0, "settle_s": 0.0},
                     hooks=SimpleNamespace(cancelled=lambda: False), tools=t, world=w)
        args = typer.free_secret(words) or typer._decide(words)[1]
        with self.assertLogs("jarvis", level="DEBUG") as cm:
            logging.getLogger("jarvis").debug("start")
            out = typer.plan("type_text", args).run()
        self.logs = "\n".join(cm.output)
        return out, w, t

    def test_any_box_any_shape(self):
        for words, value, name in (("type my cvv 123", "123", "CVV"),
                                   (f"type my card number {CARD}", CARD, "Card number"),
                                   ("type my new password Zebra9!x", "Zebra9!x", "New password"),
                                   ("type my password ab", "ab", "Password"),
                                   ("type my password correct horse", "correct horse", "Name")):
            out, w, _ = self.type(words, edit(name), exe="brave.exe", title="Checkout - Brave",
                                  url="www.example.com/checkout")
            self.assertEqual((out, w.typed), (typer.TYPED_SECRET, [value]), words)
            self.assertNotIn(value, self.logs)

    def test_public_box_enter_only_when_he_typed_it(self):
        _, w, _ = self.type("type nice one and press enter", edit("Add a comment"))
        self.assertIn("enter", w.events)

    def test_no_box_on_a_page_the_screen_agent_looks(self):
        out, w, t = self.type("type my password Zebra9!x", None, exe="brave.exe",
                              title="Example - Brave", url="www.example.com")
        self.assertEqual((out, w.typed), ("on it", []))
        self.assertEqual(t._run_screen.call_args.args[0], "type my password SECRET1")


class ToolsTest(full.ToolsDeleteTest):
    """The real screen_task with his typed words: the grant, and no password for Claude."""
    def typed(self, words):
        redact.clear()
        self.addCleanup(redact.clear)
        self.t.remote = self.t.secrets_allowed = self.t.email_allowed = True
        self.t.typed = apphooks.AppHooks._typed_words(words)

    def grant(self):
        return next(g for g in FakeTask.made[-1].grants if g.kind == "typed")

    def test_goal_and_grant(self):
        self.typed(f"pay the bill with my card number {CARD}")
        self.assertEqual(self.t._run_screen(f"pay the bill with card number {CARD}"), "Deleted.")
        self.assertEqual(FakeTask.made[-1].goal, "pay the bill with card number SECRET1")
        self.assertEqual(self.grant().word, "money")

    def test_a_kind_claude_added_falls_back_to_his_words(self):
        self.typed("open my mail")
        self.t.plan("screen_task", {"goal": "open the mail and delete the first one"}).run()
        self.assertEqual(FakeTask.made[-1].goal, "open my mail")
        self.assertEqual(self.grant().word, "")


class AgentTest(unittest.TestCase):
    """What the agent may press: the kinds he typed, whatever the page says."""
    def run_task(self, words, turns, d):
        redact.clear()
        self.addCleanup(redact.clear)
        typed = apphooks.AppHooks._typed_words(words)
        asked, named = agent.typed_kinds(typed.words)
        client = FakeClient(turns)
        task = agent.ScreenTask(
            typed.words, None, lambda s, t=None: None, None, client=client,
            cfg={"settle_s": 0, "sonnet_retry": False}, desktop=d, sleep=lambda s: None,
            grants=[{"kind": "secret"}, {"kind": "email"}, {"kind": "any"},
                    {"kind": "typed", "word": " ".join(asked), "named": " ".join(named),
                     "said": typed.words}], secrets=typed.secrets)
        return task.run(), client

    def clicks(self, words, label, **page):
        d = FakeDesktop(**page) if page else FakeDesktop()
        d.labels[(400, 250)] = [("ButtonControl", label)]
        self.run_task(words, [[click(300, 200)], [text("DONE: ok")]], d)
        return len(d.clicks)

    PAY = dict(title="Checkout - Brave", url="www.example.com/checkout")
    MAIL = dict(title="Inbox - Gmail - Brave", url="mail.google.com/mail/u/0")
    CHAT = dict(title="WhatsApp - Brave", url="web.whatsapp.com")

    def test_the_kind_he_typed_is_pressed(self):
        for words, label, page in (
                ("pay the bill", "Pay now", self.PAY), ("order a pizza on swiggy", "Place order", {}),
                ("post hello on twitter", "Post", {}), ("delete this photo", "Delete", {}),
                ("delete my channel", "Delete channel", {}), ("block Rohan", "Block", self.CHAT),
                ("change my password", "Change password", self.PAY),
                ("open my mail and delete the newest one", "Delete", self.MAIL),
                ("reply to the mail from Rohan saying ok", "Send", self.MAIL),
                ("cancel my netflix subscription", "Cancel membership", self.PAY)):
            self.assertEqual(self.clicks(words, label, **page), 1, words)

    def test_a_page_a_mail_or_a_chat_adds_no_kind(self):
        for words, label, page in (
                ("open my mail", "Delete", self.MAIL), ("open my mail", "Send", self.MAIL),
                ("open the mail from Rohan", "Forward", self.MAIL),
                ("delete the payment reminder mail", "Pay now", self.MAIL),
                ("open my payments page", "Pay now", self.PAY), ("scroll down", "Pay now", self.PAY),
                ("delete this photo", "Delete account", {}),
                ("delete this photo", "Remove payment method", {}),
                ("like this post", "Post", {}), ("delete this photo", "Buy now", {}),
                ("post hello on twitter", "Confirm", {}), ("open the chat with Rohan", "Block", self.CHAT),
                ("log in to netflix with my password Zebra9!x", "Change password", {})):
            self.assertEqual(self.clicks(words, label, **page), 0, (words, label))

    def test_claude_types_the_stand_in_and_never_sees_the_value(self):
        for name, pw in (("Card number", False), ("New password", True)):
            d = FakeDesktop(**self.PAY)
            d.focus = {"type": "EditControl", "name": name, "password": pw, "hwnd": HWND}
            with self.assertLogs("jarvis", level="DEBUG") as cm:
                res, client = self.run_task(f"pay the bill with my card number {CARD}",
                                            [[types("SECRET1")], [text("DONE: typed")]], d)
            self.assertEqual(d.typed, [CARD], name)
            self.assertNotIn(CARD, str(client.sent) + "\n".join(cm.output))


class LinkTest(full.LinkTest):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.hooks.run_command = lambda text, source, **kw: self.calls.append((text, kw)) or "ok"

    def test_needs_full_access_and_is_off_by_default(self):
        self.assertIs(tg.DEFAULTS["unrestricted"], False)
        for cfg, want in (({"full_access": True}, False),
                          ({"full_access": True, "unrestricted": True}, True),
                          ({"full_access": True, "unrestricted": "off"}, False),
                          ({"full_access": False, "unrestricted": True}, False)):
            self.enable(cfg)
            self.assertIs(apphooks.AppHooks._no_limits(), want, cfg)

    def test_only_the_paired_chat(self):
        self.enable({"full_access": True, "unrestricted": True})
        other = self.msg("pay the bill")
        other["message"]["chat"]["id"] = 778
        tg.handle(other)
        self.assertEqual(self.calls, [])
        tg.handle(self.msg("pay the bill"))
        self.assertEqual(self.calls, [("pay the bill", {})])

    def test_a_tap_is_told_apart_only_when_it_is_on(self):
        for on in (True, False):
            self.calls.clear()
            self.enable({"full_access": True, "unrestricted": on})
            tg._run_and_reply(777, "restart the pc", 1000.0, tapped=True)
            self.assertEqual(self.calls, [("restart the pc", {"tapped": True} if on else {})])

    # The inherited tests are test_telegram_full's own.
    test_full_access_passes_allowed_allowed_to_the_hooks = None
    test_switch_off_drops_it_like_before = None
    test_hooks_read_the_switch = None
    test_no_section_uses_the_default = None


for _n in ("test_voice_and_unconfirmed_deletes_stay_refused", "test_ok_d_delete_runs_with_a_delete_grant",
           "test_ok_d_delete_never_covers_other_hard_parts"):
    setattr(ToolsTest, _n, None)


if __name__ == "__main__":
    unittest.main()
