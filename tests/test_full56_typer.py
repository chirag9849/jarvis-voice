"""Full look with Opus 5.6, 2026-12-22: "allowed, allowed" for Enter in a chat was kept
when he moved to another tab of the same browser window meanwhile."""
import unittest

from jarvis import tools, typer
from tests.test_typer import Base, FakeWorld, edit

CHAT, SHOP = "https://web.whatsapp.com/", "https://www.amazon.in/gp/buy/spc"


class OtherTabTests(Base):
    def ask(self, how):
        focus = edit("Type a message", rect=(600, 1000, 1800, 1040))
        w = self.on(FakeWorld(url=CHAT, title="WhatsApp - Brave", focus=focus))
        out = typer.press_enter() if how == "press" else \
            self.run_plan({"text": "hello", "enter": True})
        self.assertIsInstance(out, tools.Confirm, how)
        w.events.clear()
        return w, out

    def test_enter_is_not_pressed_in_another_tab(self):
        for how in ("press", "typed"):
            w, out = self.ask(how)
            w.urls[w.fg], w.titles[w.fg], w.focus = SHOP, "Place your order - Brave", None
            self.assertIn("changed", str(out.resume()).lower())
            self.assertEqual(w.events, [], how)

    def test_the_same_chat_still_sends(self):
        for how in ("press", "typed"):
            w, out = self.ask(how)
            out.resume()
            self.assertEqual(w.events, ["enter"], how)


if __name__ == "__main__":
    unittest.main()
