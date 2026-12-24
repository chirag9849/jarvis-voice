"""Control mode (app._control_gives): a close or typing runs without a question only on his own
words, never on what Claude decided. A fake Claude agrees to everything: every room line must
still ask, every true command must go."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import wincontrol
from jarvis.tools import Confirm
from test_stress_helpers import make_app, quiet_logs
from tests.test_wincontrol import FakeWorld

ROOM = [s for s in json.loads((Path(__file__).parent / "control_sentences.json")
                              .read_text("utf8"))["room"]
        if any(w in s for w in ("close", "type", "write"))]
# More talk in the room that uses the same words.
ROOM += ["close the window it's cold", "close the drawer please", "close the door behind you",
         "close the box and give it to me", "type of laptop should I buy", "what type of phone is it",
         "I will write it later", "write to me when you land", "close the book on that one",
         "type two diabetes is a thing", "the type is wrong", "close it, it's cold",
         "close the blinds"]

CLOSES = ["close it", "close this", "close that window", "band karo", "please close it",
          "close the window", "can you close it now", "close this window please",
          "close notepad", "close the downloads folder", "close the calculator",
          "jarvis close notepad", "close spotify"]
TYPES = ["type hello", "type hello world", "write hello", "please type hello", "likho hello",
         "enter hello", "type hello in the box", "jarvis write hello there",
         "can you type hello", "type in hello", "key in hello", "type hello please"]


class Gives(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.app = make_app(tmp.name)
        self.app.control = object()
        w = FakeWorld()
        w.add_app(400, 40, "explorer.exe", "Downloads - File Explorer", cls="CabinetWClass")
        w.add_app(300, 30, "spotify.exe", "Spotify Premium")
        w.add_app(200, 20, "notepad.exe", "todo.txt - Notepad")
        w.add_app(100, 10, "calc.exe", "Calculator")
        w.fg = 200
        from unittest import mock
        p = mock.patch.object(wincontrol, "WORLD", w)
        p.start()
        self.addCleanup(p.stop)
        wincontrol.enable({})
        self.addCleanup(wincontrol.disable)

    def gives(self, kind, said, question, alt=None):
        """What a Claude that agrees to everything gets from control mode."""
        confirm = Confirm(question, lambda: "done", kind)
        meta = {"control": True}
        if alt is not None:
            meta["alt"] = alt
        entry = {"answering": True}
        return self.app._control_gives(said, confirm, entry, meta) and confirm.given

    def test_room_talk_is_never_the_ok(self):
        self.assertGreaterEqual(len(ROOM), 25)
        for said in ROOM:
            if wincontrol.says_close(said):
                self.assertFalse(self.gives("close", said, "Close Notepad?"), said)
                self.assertFalse(self.gives("close", said, "Close the window?"), said)
            self.assertFalse(self.gives("type", said, 'Type "hello" into the box?'), said)
            self.assertFalse(self.gives("type", said, 'Type "Rohan" into the box?'), said)

    def test_true_close_commands_go(self):
        for said in CLOSES:
            self.assertTrue(self.gives("close", said, "Close Notepad?"), said)

    def test_one_close_per_spoken_line(self):
        """The early and the final hearing of one line never close two windows."""
        def hear(uid, said="close it"):
            confirm = Confirm("Close Notepad?", lambda: "done", "close")
            meta = {"control": True, "gen": SimpleNamespace(task=SimpleNamespace(uid=uid))}
            return self.app._control_gives(said, confirm, {"answering": True}, meta)
        self.assertTrue(hear(7))
        self.assertFalse(hear(7))                  # the same line again: no second close
        self.assertFalse(hear(7, "close this"))
        self.assertTrue(hear(8))                   # a new line is a new close
        self.assertTrue(hear(9, "close notepad"))  # named closes are not limited
        self.assertTrue(hear(9, "close notepad"))

    def close_with(self, front0, said="close it"):
        confirm = Confirm("Close the window?", lambda: "done", "close")
        meta = {"control": True, "no_wake": True, "front0": front0}
        got = self.app._control_gives(said, confirm, {"answering": True}, meta)
        return got, confirm

    def test_a_whole_brave_is_never_given(self):
        for q in ("Close Brave with all its tabs?", "Close Brave with all 5 tabs?"):
            for said in ("close the window", "close this window", "close Brave",
                         "close the browser"):
                self.assertFalse(self.gives("close", said, q), (said, q))
        self.assertTrue(self.gives("close", "close notepad", "Close Notepad?"))

    def test_quit_it_closes_nothing_by_itself(self):
        for said in ("quit it", "quit this", "quit that"):
            self.assertFalse(self.gives("close", said, "Close Notepad?"), said)
        self.assertTrue(self.gives("close", "quit notepad", "Close Notepad?"))

    def test_front_recorded_at_the_start_decides_the_bare_close(self):
        w = wincontrol.WORLD
        rec = dict(wincontrol._read_front(w), ok=True)       # Notepad when he began
        self.assertEqual(rec["exe"], "notepad.exe")
        got, _ = self.close_with(rec)                        # unchanged: the rule as before
        self.assertTrue(got)
        w.fg = 300                                           # he switched before it ran
        got, c = self.close_with(rec)
        self.assertFalse(got)                                # asks, naming the window now in front
        self.assertIn("Spotify Premium", c.question)
        got, _ = self.close_with(rec, "close notepad")       # a named close is not a bare one
        self.assertTrue(got)

    def test_no_record_keeps_the_old_behaviour(self):
        for rec in (None, {"ok": False}):
            wincontrol.WORLD.fg = 200
            self.assertTrue(self.close_with(rec)[0])
            wincontrol.WORLD.fg = 300
            self.assertTrue(self.close_with(rec)[0])         # read at decision time, no open lately

    def test_true_typing_commands_go(self):
        for said in TYPES:
            self.assertTrue(self.gives("type", said, 'Type "hello" into the box?'), said)

    def test_claude_choosing_a_tool_is_no_ok(self):
        # Claude typed something he never said, or closed what his words did not name.
        self.assertFalse(self.gives("type", "write a letter to grandma",
                                    'Type "Dear grandma" into the box?'))
        self.assertFalse(self.gives("type", "type hello", 'Type "goodbye" into the box?'))
        self.assertFalse(self.gives("close", "close the drawer", "Close Notepad?"))

    def test_the_other_hearing_counts_too(self):
        self.assertFalse(self.gives("close", "close it", "Close Notepad?",
                                    alt="close the window it's cold"))
        self.assertFalse(self.gives("type", "type hello", 'Type "hello" into the box?',
                                    alt="the type of hello"))
        self.assertTrue(self.gives("close", "close it", "Close Notepad?", alt="close it"))

    def test_closing_everything_and_other_kinds_still_ask(self):
        self.assertFalse(self.gives("close", "close everything", "Close all?"))
        self.assertFalse(self.gives("send", "type hello", "Send it?"))


if __name__ == "__main__":
    unittest.main()
