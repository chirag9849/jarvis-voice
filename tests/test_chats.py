"""jarvis.chats: which Claude chats are done, and one note when one is. Made-up chat files in a
temp folder, a fake clock and fake hooks: never his real chats, box, screen or log."""
import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import apphooks, chats, extras, replypick

sys.path.insert(0, str(Path(__file__).parent))
from test_screen_tiers import make_app  # noqa: E402
from tests.test_control_talk import TalkBase  # noqa: E402

NOW = 1_800_000_000.0
SECRET = "purple elephants"          # stands in for what is said in a chat


def at(ago):
    return datetime.fromtimestamp(NOW - ago, timezone.utc).isoformat().replace("+00:00", "Z")


def line(kind, content, ago, stop=None, **kw):
    msg = {"role": kind, "content": content}
    if kind == "assistant":
        msg["stop_reason"] = stop
    return {"type": kind, "isSidechain": False, "message": msg, "timestamp": at(ago),
            "entrypoint": "claude-desktop", "cwd": "D:\\Projects\\Garden", **kw}


def said(ago, text=SECRET, **kw):
    return line("user", text, ago, **kw)


def ended(ago, text=f"All about {SECRET}.", **kw):
    return line("assistant", [{"type": "text", "text": text}], ago, "end_turn", **kw)


def step(ago, name="Bash", i="t1"):
    return line("assistant", [{"type": "tool_use", "id": i, "name": name, "input": {"q": SECRET}}], ago, "tool_use")


def result(ago, i="t1"):
    return line("user", [{"type": "tool_result", "tool_use_id": i, "content": SECRET}], ago)


def begun(ago, i="t1"):
    return {"type": "call-started", "toolUseId": i, "timestamp": at(ago)}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "projects"
        self.now = NOW
        for p in (mock.patch.object(chats, "ROOT", self.root), mock.patch.object(chats, "clock", lambda: self.now),
                  mock.patch.object(chats, "_start", lambda: None),       # tests call tick()
                  mock.patch.object(chats, "_full_screen", lambda: False),
                  mock.patch("jarvis.idlereplay.idle_input_seconds", lambda: 0.0),
                  mock.patch.object(replypick, "ON", True)):
            p.start()
            self.addCleanup(p.stop)
        self.pcs = mock.Mock(call_app=mock.Mock(return_value=None), mic_taken=mock.Mock(return_value=None))
        self.hooks = mock.Mock(app=SimpleNamespace(is_away=mock.Mock(return_value=False),
                                                   listener=SimpleNamespace(pc_sound=self.pcs)))
        self.hooks.is_gaming.return_value = self.hooks.busy.return_value = False
        chats.enable({}, hooks=self.hooks)
        self.addCleanup(chats.stop)

    def put(self, name, *lines, title="Website", folder="D--work-Garden", ago=0, raw=b""):
        d = self.root / folder
        d.mkdir(parents=True, exist_ok=True)
        if title:
            lines = ({"type": "custom-title", "customTitle": title}, *lines)
        f = d / f"{name}.jsonl"
        f.write_bytes(b"".join(json.dumps(x).encode() + b"\n" for x in lines) + raw)
        os.utime(f, (NOW - ago, NOW - ago))
        chats._listed = None
        return f

    def helper(self, chat, ago):
        d = chat.with_suffix("") / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "agent-1.jsonl"
        f.write_text("not looked into", encoding="utf-8")
        os.utime(f, (self.now - ago, self.now - ago))

    def later(self, s):
        self.now += s
        chats._listed = None

    def state(self, *lines, **kw):
        self.put("a", *lines, **kw)
        got = chats.read()[0]
        return got[0].state if got else None


class States(Base):
    def test_finished(self):
        self.assertEqual(self.state(said(900), ended(540)), "done")
        self.assertIn("1. Website: finished 9 min ago", chats.list_text().box)

    def test_what_the_app_writes_after_the_end_changes_nothing(self):
        self.assertEqual(self.state(said(900), ended(540), {"type": "system", "subtype": "turn_duration"},
                                    {"type": "cost-state"}, {"type": "something-new", "x": [1]}), "done")

    def test_asks_with_a_question_card(self):
        for tool in ("AskUserQuestion", "ExitPlanMode"):
            self.assertEqual(self.state(said(900), step(800, tool)), "ask", tool)

    def test_asks_in_its_last_words(self):
        self.assertEqual(self.state(said(900), ended(540, "Done.\n\n**Shall I publish it?**\n")), "ask")
        self.assertEqual(self.state(said(900), ended(540, "Why? Because.\nIt is live.")), "done")

    def test_working(self):
        self.assertEqual(self.state(said(20)), "working")
        self.assertEqual(self.state(said(900), step(60)), "working")
        self.assertEqual(self.state(said(900), step(60), result(30)), "working")

    def test_a_long_step_that_began_is_work(self):
        self.assertEqual(self.state(said(1900), step(1800), begun(1799)), "working")

    def test_a_quiet_step_that_never_began_is_a_maybe(self):
        self.assertEqual(self.state(said(900), step(600)), "quiet")
        self.assertIn("quiet for 10 min, maybe waiting for your OK", chats.list_text().box)

    def test_stopped(self):
        self.assertEqual(self.state(said(900)), "stopped")
        self.assertEqual(self.state(said(90), step(80), said(60, [{"type": "text", "text": "[Request interrupted by user]"}])),
                         "stopped")
        self.assertEqual(self.state(said(90), ended(60, "API Error", isApiErrorMessage=True)), "stopped")

    def test_a_helper_at_work_means_working(self):
        f = self.put("a", said(900), ended(540))
        self.helper(f, 60)
        self.assertEqual(chats.read()[0][0].state, "working")
        self.helper(f, 500)
        chats._listed = None
        self.assertEqual(chats.read()[0][0].state, "done")

    def test_a_helpers_line_last(self):
        self.assertEqual(self.state(said(900), ended(540), step(10) | {"isSidechain": True}), "done")

    def test_a_stop_hook_sends_it_on(self):
        self.assertEqual(self.state(said(900), ended(40), said(30, isMeta=True)), "working")

    def test_a_command_of_the_app_is_no_message(self):
        self.assertEqual(self.state(said(900), ended(540), said(100, "<command-name>/model</command-name>"),
                                    said(100, "<local-command-stdout>x</local-command-stdout>")), "done")

    def test_half_written_last_line(self):
        self.assertEqual(self.state(said(900), ended(540), raw=b'{"type":"user","mess'), "done")
        self.assertEqual(self.state(said(900), ended(540), raw=b'\xff\xfe\x00\n[1,2]\n"x"\nnull\n'), "done")


class Reading(Base):
    def test_names(self):
        self.put("a", {"type": "ai-title", "aiTitle": "Given"}, ended(60), title="His own")
        self.put("b", {"type": "ai-title", "aiTitle": "Given"}, ended(61), title=None)
        self.put("c", ended(62), title=None, folder="X--other")
        self.assertEqual([c.title for c in chats.read()[0]], ["His own", "Given", "Garden"])

    def test_left_out(self):
        self.put("a", ended(60))
        self.put("b", ended(60, entrypoint="sdk-cli"), title="Program")
        self.put("c", ended(60), title="Watcher", folder="X-observer-sessions")
        self.put("d", ended(90_000), title="Old, touched by the app")
        self.put("e", ended(90_000), title="Old", ago=90_000)
        self.put("f", {"type": "mode"}, title="Not begun")
        got, unread, _ = chats.read()
        self.assertEqual([c.title for c in got], ["Website"])
        self.assertEqual(unread, 0)

    def test_a_chat_that_went_on_in_a_new_file(self):
        self.put("a", ended(9000))
        self.put("b", said(10))
        self.assertEqual([c.state for c in chats.read()[0]], ["working"])

    def test_big_file_reads_only_its_end(self):
        big = [{"type": "attachment", "x": "y" * 1000}] * 6000
        f = self.put("a", *big, said(900), ended(540), title=None)
        self.assertGreater(f.stat().st_size, chats.TAIL_BIG)
        self.assertEqual(chats.read()[0][0].state, "done")
        self.put("a", said(900), ended(540), *big[:600])                      # the end alone holds no message
        self.assertEqual(chats.read()[0][0].state, "done")

    def test_only_chat_files_are_opened(self):
        f = self.put("a", ended(540))
        self.helper(f, 10)
        (self.root.parent / ".claude.json").write_text("{}")
        real, seen = open, []

        def spy(p, *a, **k):
            seen.append(Path(p).name)
            return real(p, *a, **k)
        with mock.patch("builtins.open", spy):
            chats.list_text()
        self.assertEqual(seen, ["a.jsonl"])

    def test_says_so_when_it_cannot_tell(self):
        self.assertEqual(chats.list_text(), chats.NO_FOLDER)
        self.root.mkdir(parents=True)
        chats._listed = None
        self.assertEqual(chats.list_text(), chats.NONE)
        self.put("a", raw=b"\x00\x01 a new format" * 9000, title=None)
        self.assertEqual(chats.list_text(), chats.CANT_READ)
        self.put("a", {"kind": "turn", "words": "x"}, title=None)              # small, and new
        self.assertEqual(chats.list_text(), chats.CANT_READ)
        self.put("a", raw=b"a new format" * 9000, title=None)
        self.put("b", ended(60))
        self.assertIn("I couldn't read 1 more, so I can't tell about it.", chats.list_text().box)

    def test_a_file_that_is_locked_or_gone(self):
        self.put("a", ended(60))
        with mock.patch("builtins.open", side_effect=PermissionError):
            self.assertEqual(chats.list_text(), chats.CANT_READ)

    def test_order_and_most(self):
        self.put("w", said(5), title="W")
        self.put("q", step(900), title="Q")
        self.put("k", step(900, "AskUserQuestion"), title="K")
        for i in range(5):
            self.put(f"d{i}", ended(100 + i), title=f"D{i}")
        got = chats.list_text().box.splitlines()
        self.assertEqual([x.split(":")[0] for x in got[1:7]], ["1. K", "2. D0", "3. D1", "4. D2", "5. D3", "6. D4"])
        self.assertEqual(got[7], "And 2 more.")


class Words(Base):
    def setUp(self):
        super().setUp()
        self.put("a", said(5), title="Website")
        self.put("b", said(6), title="Garden plan two")
        self.put("c", said(7), title="Garden plan three")

    def one(self, text, alt=None):
        return chats.match(text, alt)

    def test_list(self):
        for t in ("Which chats are done?", "Hey Jarvis, which of my Claude chats are finished?", "Are my chats done yet?",
                  "which cloud chats are done", "Which chats need me?", "which chats are waiting for me",
                  "Have any chats finished?", "What are my Claude chats doing?",
                  "which chats are still working"):
            self.assertEqual(self.one(t), ("chats", {"op": "list"}), t)
        self.assertEqual(self.one("kaunse chats done ho gaye"), ("chats", {"op": "list"}))

    def test_watch(self):
        for t, name in (("Tell me when Website is done.", "website"), ("let me know when the website chat is finished", "website"),
                        ("Can you tell me once garden plan two finishes?", "garden plan two"),
                        ("tell me when Claude is done", ""), ("tell me when the chats are done", ""),
                        ("jab website done ho jaye to batana", "website"),
                        ("tell me when the website chat on Claude is done", "website"),
                        ("tell me when the poetry chat is done", "poetry")):
            self.assertEqual(self.one(t), ("chats", {"op": "watch", "name": name}), t)

    def test_not_his_claude_chats(self):
        for t in ("Which WhatsApp chats are done?", "which chats are unread", "open the website chat", "tell me when the timer is done",
                  "tell me when the download is done", "Tell me when it's done.", "tell me when the match is over",
                  "tell me when Priya's WhatsApp chat is done", "tell me when dinner is ready", "tell me about the website",
                  "tell me when the laundry is finished", "is the website done", "stop telling me", "stop",
                  "tell me when the video is done and the chat is finished", "how was the chat", ""):
            self.assertIsNone(self.one(t), t)

    def test_a_title_with_such_a_word(self):
        self.put("d", said(5), title="Telegram link")
        self.assertEqual(self.one("tell me when telegram link is done")[1]["name"], "telegram link")

    def test_two_hearings(self):
        self.assertIsNone(self.one("which chats are done", "what a lovely evening"))
        self.assertIsNone(self.one("which chats are done", "which WhatsApp chats are done"))
        self.assertEqual(self.one("tell me when the wet sight chat is done", "tell me when the website chat is done")[1]["name"],
                         "website")

    def test_stop_telling(self):
        self.assertEqual(self.one("stop telling me about the chats"), ("chats", {"op": "unwatch"}))
        chats.watch("website")
        self.assertEqual(self.one("Stop telling me."), ("chats", {"op": "unwatch"}))
        self.assertEqual(chats.unwatch(), "OK, I won't tell you about that chat.")
        self.assertEqual(chats._watches, [])

    def test_off(self):
        chats.stop()
        self.assertIsNone(self.one("which chats are done"))


class Watching(Base):
    def test_one_note_when_it_ends(self):
        self.put("a", said(5))
        self.assertIn("Website", chats.watch("website").box)
        self.assertTrue(chats.tick())
        self.put("a", said(5), ended(-10))
        self.later(20)
        self.assertTrue(chats.tick())                       # ended 10 s ago: it may go on
        self.put("a", said(5), ended(-10), said(-25, isMeta=True))
        self.later(20)
        self.assertTrue(chats.tick())                       # it did
        self.put("a", said(5), ended(-10), said(-25, isMeta=True), ended(-45))
        self.later(30)
        self.assertFalse(chats.tick())
        self.hooks.show.assert_called_once()
        self.assertEqual(self.hooks.show.call_args[0][0].box, "Website finished its turn.")
        self.assertFalse(chats.tick())
        self.hooks.show.assert_called_once()

    def test_other_ends(self):
        for lines, want in (((step(-10, "AskUserQuestion"),), "asks you something"), ((ended(-10, "Go on?"),), "asks you something"),
                            ((said(-10, "[Request interrupted by user]"),), "stopped before it finished")):
            self.now = NOW
            self.put("a", said(5))
            chats.watch("website")
            self.put("a", said(5), *lines)
            self.later(60)
            self.assertFalse(chats.tick())
            self.assertIn(want, self.hooks.show.call_args[0][0].box)

    def test_waits_for_a_helper(self):
        f = self.put("a", said(5))
        chats.watch("website")
        self.put("a", said(5), ended(-10))
        self.later(60)
        self.helper(f, 5)
        self.assertTrue(chats.tick())
        self.later(400)
        self.assertFalse(chats.tick())

    def test_waits_while_something_is_in_the_way(self):
        self.put("a", said(5))
        chats.watch("website")
        self.put("a", said(5), ended(-10))
        self.later(60)
        ways = {"game": self.hooks.is_gaming, "command": self.hooks.busy, "away": self.hooks.app.is_away,
                "call": self.pcs.call_app, "dictation": self.pcs.mic_taken}
        for name, fn in ways.items():
            fn.return_value = "x"
            self.assertTrue(chats.tick(), name)
            fn.return_value = None
        with mock.patch.object(chats, "_full_screen", lambda: True):
            self.assertTrue(chats.tick())
        self.hooks.show.assert_not_called()
        self.assertFalse(chats.tick())
        self.hooks.show.assert_called_once()

    def test_he_is_not_at_the_keys(self):
        self.put("a", said(5))
        chats.watch("website")
        self.put("a", said(5), ended(-10))
        self.later(60)
        with mock.patch("jarvis.idlereplay.idle_input_seconds", lambda: 300.0):
            chats.tick()
        self.hooks.show.assert_not_called()
        self.assertEqual(self.hooks.show_until_input.call_args[0][0].box, "Website finished its turn.")

    def test_it_ends_by_itself(self):
        self.put("a", said(5), step(1))
        chats.watch("website")
        self.put("a", said(5), step(-chats.WATCH_S))
        self.later(chats.WATCH_S - 5)
        self.assertTrue(chats.tick())
        self.later(10)
        self.assertFalse(chats.tick())
        self.assertIn("has not finished after 3 hours", self.hooks.show.call_args[0][0].box)

    def test_a_note_held_all_day_is_dropped(self):
        self.put("a", said(5))
        chats.watch("website")
        self.hooks.is_gaming.return_value = True
        self.later(chats.HELD_S - 5)
        self.assertTrue(chats.tick())
        self.later(10)
        self.assertFalse(chats.tick())
        self.hooks.show.assert_not_called()

    def test_the_file_goes_away(self):
        f = self.put("a", said(5))
        chats.watch("website")
        f.unlink()
        self.assertEqual([chats.tick() for _ in range(4)], [True, True, True, False])
        self.assertIn("I can't read Website any more", self.hooks.show.call_args[0][0].box)

    def test_what_he_is_told_at_once(self):
        self.put("a", said(900), ended(540))
        self.put("b", said(5), title="Garden plan two")
        self.put("c", said(6), title="Garden plan three")
        self.assertEqual(chats.watch("website").box, "Website: finished 9 min ago.")
        self.assertTrue(chats.watch("garden plan").box.startswith("Which one?"))
        self.assertTrue(chats.watch("").box.startswith("Which one?"))
        self.assertTrue(chats.watch("last").box.startswith("Which one?"))
        self.assertTrue(chats.watch("poetry").box.startswith("That name is not among"))
        self.assertEqual(chats._watches, [])
        self.assertEqual(chats.match("tell me when number 2 is done"), ("chats", {"op": "watch", "name": "number 2"}))
        self.assertIn("Garden plan two", chats.watch("number 2").box)
        self.later(chats.SAID_S + 1)
        self.assertIsNone(chats.match("tell me when number 2 is done"))

    def test_the_only_one_at_work(self):
        self.put("a", said(5))
        self.put("b", ended(60), title="Other")
        self.assertIn("Website", chats.watch("").box)

    def test_at_most_five(self):
        for i in range(6):
            self.put(f"c{i}", said(5), title=f"Name{i} plan")
        got = [chats.watch(f"name{i} plan") for i in range(6)]
        self.assertEqual(len(chats._watches), 5)
        self.assertIn("already watch 5", got[-1])


class Thread(Base):
    def test_no_thread_without_a_watch_and_none_after(self):
        self.put("a", said(5))
        names = lambda: [t.name for t in threading.enumerate() if t.name == "jarvis-chats"]  # noqa: E731
        with mock.patch.object(chats, "_start", _START), mock.patch.object(chats, "CHECK_S", 0.02):
            chats.list_text()
            self.assertEqual(names(), [])
            chats.watch("website")
            self.assertEqual(names(), ["jarvis-chats"])
            t = chats._thread
            self.put("a", said(900), ended(540))
            t.join(5)
            self.assertFalse(t.is_alive())
            self.hooks.show.assert_called_once()
            self.put("a", said(5))
            chats.watch("website")
            t = chats._thread
            chats.stop()                                    # shut down with a watch open
            t.join(5)
            self.assertFalse(t.is_alive())
            self.hooks.show.assert_called_once()


_START, _FULL = chats._start, chats._full_screen


class NamesStayInTheBox(Base):
    """What he reads has the names; the logs, his command history and memory only a count."""

    def run_app(self, text):
        a, mod = make_app()
        del a._flash
        a.extras_on, a.listener, a.control, a._wake_paused_at = True, None, None, 0.0
        entry = {}
        with mock.patch.object(extras, "MODULES", ("chats",)), mock.patch.object(extras, "_on", True), \
                mock.patch("jarvis.app.time.sleep"), self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("jarvis").info("start")
            a._decide_and_act(text, 0, None, entry, {})
        return a, entry, " ".join(logs.output)

    def test_list_and_watch(self):
        self.put("a", said(900), ended(540), title="Blue Kettle")
        self.put("b", said(5), title="Green Kettle")
        a, entry, logs = self.run_app("which chats are done")
        shown = str(a.overlay.message.call_args)
        self.assertIn("1. Blue Kettle: finished 9 min ago", shown)
        self.assertNotIn(SECRET, shown)
        self.assertEqual(entry["outcome"], "done: Claude chats: 1 finished, 1 working.")
        self.assertNotIn("Kettle", logs + json.dumps(entry) + str(a.memory.mock_calls))
        a.brain.decide.assert_not_called()
        a, entry, logs = self.run_app("tell me when the green chat is done")
        self.assertIn("Green Kettle", str(a.overlay.message.call_args))
        self.assertNotIn("Kettle", logs + json.dumps(entry) + str(a.memory.mock_calls))

    def test_the_note(self):
        a, _ = make_app()
        a.extras_on, a._forward_away = False, mock.Mock()
        a._busy, a._stopping, a._handle_done = threading.Lock(), False, True
        hooks = apphooks.AppHooks(a)
        note = chats.BoxOnly("Blue Kettle finished its turn.", "News.")
        hooks.show_until_input(note, status="Claude")
        self.assertIn("Blue Kettle", str(a.overlay.message.call_args))
        a._forward_away.assert_called_once_with("News.")
        with mock.patch.object(hooks, "_wait_free", return_value=False), self.assertLogs("jarvis.hooks") as logs:
            hooks.show(note)
        self.assertNotIn("Kettle", str(logs.output))

    def test_full_screen_on_any_screen(self):
        for style, ex, covers, want in ((0, 0, True, True), (0, 0, False, False), (0x00C00000, 0, True, False), (0, 0x20, True, False)):
            user32 = mock.Mock()
            user32.GetWindowLongW.side_effect = lambda h, i: style if i == -16 else ex  # noqa: B023
            with mock.patch("ctypes.windll", SimpleNamespace(user32=user32), create=True), \
                    mock.patch("jarvis.winfocus.top_windows", return_value=[(5, 1, "x")]), \
                    mock.patch("jarvis.idlereplay.covers_screen", return_value=covers):
                self.assertEqual(_FULL(), want, (style, ex, covers))

    def test_routing(self):
        self.assertIn("chats", extras.MODULES)
        self.put("a", said(5))
        from jarvis import control_gate
        self.assertIsNone(control_gate.tool("chats", {"op": "watch"}, feature=True))


class InControlMode(TalkBase):
    """There his words and what was done go to Claude with the next request."""

    def test_claude_gets_a_count_and_is_not_asked(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        from jarvis import fastlane
        for p in (mock.patch.object(chats, "ROOT", root), mock.patch.object(chats, "clock", lambda: NOW),
                  mock.patch.object(chats, "_start", lambda: None), mock.patch.object(extras, "match", chats.match),
                  mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[chats]),
                  mock.patch.object(fastlane, "enabled", lambda: False), mock.patch.object(self.app, "_extras_on", lambda: True)):
            p.start()
            self.addCleanup(p.stop)
        chats.enable({})
        self.addCleanup(chats.stop)
        self.begin()
        n = self.claude.n
        self.tell("which chats are done")
        self.assertEqual((self.box.up, self.claude.n), (chats.NONE, n))
        (root / "D--x").mkdir()
        (root / "D--x" / "a.jsonl").write_text("\n".join(map(json.dumps, (
            {"type": "custom-title", "customTitle": "Blue Kettle"}, ended(540)))), encoding="utf-8")
        os.utime(root / "D--x" / "a.jsonl", (NOW, NOW))
        chats._listed = None
        self.tell("which chats are finished")
        self.assertIn("Blue Kettle: finished 9 min ago", self.box.up)
        self.assertEqual(self.claude.n, n)
        self.assertIn("1 finished", str(self.talk.conv.turns))
        self.assertNotIn("Kettle", str(self.talk.conv.turns))

    def test_no_answer_reads_as_a_failure(self):
        from jarvis import control_talk
        for t in (chats.NONE, chats.NO_FOLDER, chats.CANT_READ, chats.unwatch()):
            self.assertFalse(control_talk.failed(t), t)


if __name__ == "__main__":
    unittest.main()
