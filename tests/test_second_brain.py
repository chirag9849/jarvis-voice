"""Second Brain by voice (design note): start, stop, ask, implement, the panel's
buttons (second_brain_control), the heard feed and "shut down" closing it too. Fakes only: no real process is started, the real mutex,
stop event and heard.jsonl are never touched (a temp folder stands in), no network, no
Claude, no GPU, no mic. Run 3 times (a design rule)."""
import json
import re
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, commands, secondbrain as sb
from jarvis.tools import SPECS, Confirm, Plan, Tools

FLAGS = sb.DETACHED_PROCESS | sb.CREATE_NEW_PROCESS_GROUP


class FakeSecondBrain:
    """Second Brain's mutex and stop event, a fake process launch and a fake clock."""

    def __init__(self, running=False):
        self.running = running
        self.mutex_checks = 0
        self.stops = 0
        self.launches = []
        self.t = 1000.0
        self.refuse_breakaway = False

    def mutex(self):
        self.mutex_checks += 1
        return self.running

    def set_event(self):
        if not self.running:
            return False
        self.stops += 1
        return True

    def popen(self, cmd, **kw):
        if self.refuse_breakaway and kw.get("creationflags", 0) & sb.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError(5, "Access is denied")
        self.launches.append((cmd, kw))
        return SimpleNamespace(pid=4242)

    def clock(self):
        return self.t


class Base(unittest.TestCase):
    running = False

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="jarvis_sb_test_"))
        exe = self.dir / ".venv" / "Scripts" / "pythonw.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        (self.dir / "data").mkdir()
        self.heard = self.dir / "data" / "heard.jsonl"
        self.fake = FakeSecondBrain(self.running)
        self.patches = [mock.patch.object(sb, "_mutex_exists", side_effect=self.fake.mutex),
                        mock.patch.object(sb, "_set_stop_event", side_effect=self.fake.set_event),
                        mock.patch.object(sb, "popen", side_effect=self.fake.popen),
                        mock.patch.object(sb, "clock", side_effect=self.fake.clock)]
        for p in self.patches:
            p.start()
        self.cfg = {"enabled": True, "dir": str(self.dir),
                    "pythonw": r".venv\Scripts\pythonw.exe", "module": "secondbrain",
                    "heard_file": r"data\heard.jsonl", "confirm_do": True}
        sb.enable(self.cfg)

    def tearDown(self):
        sb.disable()
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def tools(self, **extra):
        t = Tools.__new__(Tools)
        t.cfg = {"general": {}, "second_brain": dict(self.cfg, **extra)}
        return t

    def lines(self):
        if not self.heard.exists():
            return []
        return [json.loads(x) for x in self.heard.read_text(encoding="utf-8").splitlines()]


class StartTest(Base):
    def test_starts_the_fixed_command_detached(self):
        p = self.tools().plan("start_second_brain", {})
        self.assertEqual(p.label, "Second Brain  ·  starting")
        self.assertEqual(p.run(), "Starting Second Brain.")
        self.assertEqual(len(self.fake.launches), 1)
        cmd, kw = self.fake.launches[0]
        self.assertEqual(cmd, [str(self.dir / ".venv" / "Scripts" / "pythonw.exe"), "-m",
                               "secondbrain"])
        self.assertEqual(kw["cwd"], str(self.dir))
        self.assertEqual(kw["creationflags"], FLAGS | sb.CREATE_BREAKAWAY_FROM_JOB)
        self.assertNotIn("shell", kw)
        self.assertTrue(kw["close_fds"])

    def test_a_job_that_refuses_breakaway(self):
        self.fake.refuse_breakaway = True
        self.assertEqual(self.tools().plan("start_second_brain", {}).run(),
                         "Starting Second Brain.")
        self.assertEqual(self.fake.launches[0][1]["creationflags"], FLAGS)

    def test_already_running_starts_nothing(self):
        self.fake.running = True
        p = self.tools().plan("start_second_brain", {})
        self.assertEqual(p.label, "Second Brain  ·  already on")
        self.assertEqual(p.run(), "Second Brain is already on.")
        self.assertEqual(self.fake.launches, [])

    def test_missing_folder_says_so(self):
        (self.dir / ".venv" / "Scripts" / "pythonw.exe").unlink()
        self.assertIn("couldn't find Second Brain", self.tools().plan(
            "start_second_brain", {}).run())
        self.assertEqual(self.fake.launches, [])

    def test_off_in_settings(self):
        sb.enable(dict(self.cfg, enabled=False))
        self.assertEqual(self.tools().plan("start_second_brain", {}).run(), sb.OFF_IN_SETTINGS)
        self.assertEqual(self.fake.launches, [])
        self.assertEqual(self.fake.mutex_checks, 0)


class StopTest(Base):
    def test_stop_when_running(self):
        self.fake.running = True
        p = self.tools().plan("stop_second_brain", {})
        self.assertEqual(p.label, "Second Brain  ·  closing")
        self.assertEqual(p.run(), "Closing Second Brain.")
        self.assertEqual(self.fake.stops, 1)
        self.assertFalse(p.shutdown)                 # Jarvis stays on

    def test_stop_when_not_running(self):
        p = self.tools().plan("stop_second_brain", {})
        self.assertEqual(p.run(), "Second Brain isn't on.")
        self.assertEqual(self.fake.stops, 0)


class AskDoTest(Base):
    running = True

    def test_ask_writes_one_ask_line(self):
        p = self.tools().plan("second_brain_ask",
                              {"text": "ask second brain what's wrong with this model"})
        self.assertEqual(p.label, "Second Brain  ·  what's wrong with this model")
        self.assertIn("Asked Second Brain", p.run())
        rows = self.lines()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "ask")
        self.assertEqual(rows[0]["text"], "what's wrong with this model")
        self.assertRegex(rows[0]["t"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual(set(rows[0]), {"t", "kind", "text"})

    def test_ask_when_not_running(self):
        self.fake.running = False
        p = self.tools().plan("second_brain_ask", {"text": "what do you think"})
        self.assertEqual(p.run(), sb.NOT_ON)
        self.assertEqual(sb.NOT_ON, "Second Brain isn't on. Say 'activate second brain' first.")
        self.assertEqual(self.lines(), [])
        self.assertEqual(self.fake.launches, [])     # never started implicitly

    def test_do_waits_for_allowed_then_writes(self):
        p = self.tools().plan("second_brain_do", {"which": 2})
        c = p.run()
        self.assertIsInstance(c, Confirm)
        self.assertEqual(c.question, "Have Second Brain carry out suggestion 2?")
        self.assertEqual(self.lines(), [])           # nothing before "allowed, allowed"
        self.assertEqual(c.resume(), "Second Brain is carrying out suggestion 2.")
        rows = self.lines()
        self.assertEqual([(r["kind"], r["which"]) for r in rows], [("do", 2)])
        self.assertEqual(set(rows[0]), {"t", "kind", "which"})

    def test_do_newest_without_confirm_when_turned_off(self):
        p = self.tools(confirm_do=False).plan("second_brain_do", {})
        self.assertEqual(p.run(), "Second Brain is carrying out its newest suggestion.")
        self.assertEqual(self.lines()[0]["which"], 0)

    def test_do_when_not_running(self):
        self.fake.running = False
        self.assertEqual(self.tools().plan("second_brain_do", {}).run(), sb.NOT_ON)
        self.assertEqual(self.lines(), [])

    def test_lines_append_utf8(self):
        self.assertTrue(sb.tell("heard", "Kesariya chala do \u0915\u0947\u0938\u0930\u093f\u092f\u093e"))
        self.assertTrue(sb.tell("heard", "pause  the\nvideo"))
        raw = self.heard.read_bytes().decode("utf-8")
        self.assertEqual(raw.count("\n"), 2)
        rows = self.lines()
        self.assertIn("\u0915\u0947", rows[0]["text"])
        self.assertEqual(rows[1]["text"], "pause the video")


class TellTest(Base):
    def test_no_op_when_not_running(self):
        self.assertFalse(sb.tell("heard", "hello"))
        self.assertFalse(self.heard.exists())

    def test_no_op_when_off(self):
        sb.disable()
        self.fake.running = True
        self.assertFalse(sb.tell("heard", "hello"))
        self.assertFalse(sb.feed("hello"))
        self.assertFalse(sb.stop())
        self.assertFalse(sb.is_running())
        self.assertEqual(self.fake.mutex_checks, 0)

    def test_never_raises(self):
        self.fake.running = True
        shutil.rmtree(self.dir / "data")
        self.assertFalse(sb.tell("heard", "hello"))           # folder missing: not created
        self.assertFalse((self.dir / "data").exists())
        (self.dir / "data").mkdir()
        with mock.patch("builtins.open", side_effect=OSError("disk")):
            self.assertFalse(sb.tell("heard", "hello"))
        with mock.patch.object(sb, "_mutex_exists", side_effect=OSError("no")):
            sb._forget()
            self.assertFalse(sb.is_running())

    def test_running_check_is_cached(self):
        self.fake.running = True
        for _ in range(5):
            self.assertTrue(sb.is_running())
        self.assertEqual(self.fake.mutex_checks, 1)
        self.fake.t += sb.RUNNING_CACHE_S + 0.1
        sb.is_running()
        self.assertEqual(self.fake.mutex_checks, 2)
        sb.is_running(fresh=True)
        self.assertEqual(self.fake.mutex_checks, 3)

    def test_feed_costs_nothing_when_not_running(self):
        with mock.patch.object(sb.threading, "Thread") as th:
            self.assertFalse(sb.feed("play Kesariya"))
            th.assert_not_called()
        self.assertFalse(self.heard.exists())

    def test_feed_writes_on_a_thread_when_running(self):
        self.fake.running = True
        started = []
        real = threading.Thread

        def spy(*a, **kw):
            t = real(*a, **kw)
            started.append(t)
            return t
        with mock.patch.object(sb.threading, "Thread", side_effect=spy):
            self.assertTrue(sb.feed("play Kesariya on Spotify"))
        for t in started:
            t.join(5)
        self.assertEqual(len(started), 1)
        self.assertEqual([(r["kind"], r["text"]) for r in self.lines()],
                         [("heard", "play Kesariya on Spotify")])


class WordsTest(unittest.TestCase):
    """His phrases, through jarvis.secondbrain's rules and brain.sanity_check."""

    START = ["activate my second brain", "start second brain", "open second brain",
             "turn on the second brain", "Hey Jarvis, activate second brain.",
             "Turn second brain on."]
    STOP = ["close second brain", "stop the second brain", "turn off second brain",
            "deactivate second brain", "Shut down second brain.", "Turn second brain off.",
            "Switch off the second brain"]
    ASK = {"ask second brain what's wrong with this model": "what's wrong with this model",
           "second brain, how should I phrase this email": "how should I phrase this email",
           "tell second brain the WACC is 10.5 percent": "the WACC is 10.5 percent",
           "second brain what do you think": "what do you think",
           "Ask Second Brain to check the WACC.": "check the WACC.",
           "What do you think, second brain?": "What do you think?"}
    DO = {"second brain implement that": 0, "implement that suggestion": 0,
          "second brain do it": 0, "implement the second one": 2,
          "Implement suggestion 3.": 3, "second brain, implement the first one": 1}

    def check(self, said, tool, args, multi=False):
        return brain.sanity_check(said, tool, args, multi=multi)

    def test_start(self):
        for said in self.START:
            self.assertEqual(sb.intent(said), ("start_second_brain", {}), said)
            # Whatever the model picked: open_app would bring up Jarvis's own window.
            self.assertEqual(self.check(said, "open_app", {"name": "Second Brain"}),
                             ("start_second_brain", {}), said)
            self.assertEqual(self.check(said, "start_second_brain", {}),
                             ("start_second_brain", {}), said)

    def test_stop_never_shuts_jarvis_down(self):
        for said in self.STOP:
            self.assertEqual(sb.intent(said), ("stop_second_brain", {}), said)
            self.assertIsNone(commands.match(said, "model"), said)    # no fixed shutdown
            for tool, args in (("jarvis_shutdown", {}), ("stop_second_brain", {}),
                               ("screen_task", {"goal": said, "app": ""}),
                               ("open_app", {"name": "Second Brain"})):
                self.assertEqual(self.check(said, tool, args), ("stop_second_brain", {}),
                                 f"{said} / {tool}")

    def test_shut_down_still_means_jarvis(self):
        for said in ("shut down", "Shut down Jarvis.", "turn yourself off",
                     "shut down jarvis and second brain"):
            self.assertEqual(self.check(said, "jarvis_shutdown", {}), ("jarvis_shutdown", {}),
                             said)

    def test_ask_keeps_his_words(self):
        for said, words in self.ASK.items():
            self.assertEqual(sb.intent(said), ("second_brain_ask", {"text": words}), said)
            self.assertEqual(sb.strip_address(said), words, said)
            for tool in ("second_brain_ask", "web_search", "answer", "ask"):
                out = self.check(said, tool, {"text": said, "query": said, "question": said})
                self.assertEqual(out, ("second_brain_ask", {"text": words}), f"{said} / {tool}")

    def test_do(self):
        for said, which in self.DO.items():
            self.assertEqual(sb.intent(said), ("second_brain_do", {"which": which}), said)
            self.assertEqual(self.check(said, "second_brain_do", {"which": 0}),
                             ("second_brain_do", {"which": which}), said)

    def test_bare_do_it_and_play_it_keep_their_meaning(self):
        for said, tool, args in (("do it", "media", {"action": "play"}),
                                 ("play it", "media", {"action": "play"})):
            self.assertIsNone(sb.intent(said))
            self.assertIsNone(sb.route(said, tool, args))
            # The model picking Second Brain for them: the words don't ask (a design rule).
            self.assertEqual(self.check(said, "second_brain_do", {}), ("ignore", {}), said)

    def test_other_talk_is_not_for_it(self):
        self.assertIsNone(sb.intent("I'm building a second brain"))
        self.assertIsNone(sb.intent("open the second brain folder"))
        self.assertEqual(self.check("we need to implement this", "second_brain_do", {}),
                         ("ignore", {}))
        self.assertEqual(self.check("start the music", "start_second_brain", {}),
                         ("ignore", {}))

    def test_one_of_several_actions(self):
        said = "open second brain and play Kesariya on Spotify"
        self.assertEqual(self.check(said, "start_second_brain", {}, multi=True),
                         ("start_second_brain", {}))
        self.assertIsNone(sb.route(said, "spotify_play", {"query": "Kesariya"}, multi=True))

    def test_an_answer_to_jarvis_question(self):
        self.assertEqual(sb.intent("second brain"),
                         ("ask", {"question": "What should I ask Second Brain?"}))
        out = brain.sanity_check("what's wrong with this model", "second_brain_ask",
                                 {"text": "what's wrong with this model"}, answering=True)
        self.assertEqual(out, ("second_brain_ask", {"text": "what's wrong with this model"}))


class ControlTest(Base):
    """second_brain_control (design note, "Build voice commands"): one heard
    line per button, kind = the action, no "allowed, allowed"."""
    running = True
    REPLIES = {"pause": "Second Brain paused.", "resume": "Second Brain is watching again.",
               "clear": "Cleared the panel.", "bring_back": "Bringing the cards back.",
               "show_me": "Pointing at the newest suggestion.",
               "open_note": "Opening the note."}

    def test_each_action_writes_one_line_with_its_kind(self):
        for action, reply in self.REPLIES.items():
            self.heard.unlink(missing_ok=True)
            p = self.tools().plan("second_brain_control", {"action": action})
            self.assertTrue(p.label.startswith("Second Brain  ·  "), action)
            self.assertIsNone(p.ask)
            out = p.run()
            self.assertNotIsInstance(out, Confirm)       # no "allowed, allowed"
            self.assertEqual(out, reply)
            rows = self.lines()
            self.assertEqual(len(rows), 1, action)
            self.assertEqual(rows[0]["kind"], action)
            self.assertEqual(rows[0]["text"], "")
            self.assertEqual(set(rows[0]), {"t", "kind", "text"})
            self.assertRegex(rows[0]["t"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")

    def test_search_passes_his_words_through(self):
        p = self.tools().plan("second_brain_control",
                              {"action": "search", "text": "  terminal   growth "})
        self.assertEqual(p.label, "Second Brain  ·  search terminal growth")
        self.assertEqual(p.run(), "Searching your notes for terminal growth.")
        self.assertEqual([(r["kind"], r["text"]) for r in self.lines()],
                         [("search", "terminal growth")])

    def test_text_only_for_search(self):
        self.tools().plan("second_brain_control", {"action": "pause", "text": "stray"}).run()
        self.assertEqual(self.lines()[0]["text"], "")

    def test_search_with_nothing_asks(self):
        p = self.tools().plan("second_brain_control", {"action": "search"})
        self.assertEqual(p.ask, sb.ASK_SEARCH)
        self.assertEqual(self.lines(), [])

    def test_not_running(self):
        self.fake.running = False
        sb._forget()
        for action in sb.CONTROL_ACTIONS:
            args = {"action": action, "text": "x" if action == "search" else ""}
            p = self.tools().plan("second_brain_control", args)
            self.assertEqual(p.label, "Second Brain  ·  not on")
            self.assertEqual(p.run(), sb.NOT_ON)
        self.assertEqual(self.lines(), [])
        self.assertEqual(self.fake.launches, [])     # never started implicitly

    def test_off_in_settings(self):
        sb.enable(dict(self.cfg, enabled=False))
        self.assertEqual(self.tools().plan("second_brain_control", {"action": "clear"}).run(),
                         sb.OFF_IN_SETTINGS)

    def test_line_helper(self):
        self.assertEqual(json.loads(sb.line("pause"))["text"], "")
        row = json.loads(sb.line("search", "terminal growth"))
        self.assertEqual((row["kind"], row["text"]), ("search", "terminal growth"))

    def test_spec(self):
        spec = next(s for s in SPECS if s["name"] == "second_brain_control")
        self.assertEqual(spec["parameters"]["action"]["enum"], list(sb.CONTROL_ACTIONS))
        self.assertEqual(spec["required"], ["action"])
        self.assertIn("text", spec["parameters"])
        self.assertFalse(spec.get("internal"))
        from jarvis.tools import ToolError
        with self.assertRaises(ToolError):
            self.tools().plan("second_brain_control", {"action": "delete"})


class ControlWordsTest(unittest.TestCase):
    """The wording guard: only when he clearly talks to Second Brain (or, for a search,
    his notes). A miss beats a wrong fire."""
    C = "second_brain_control"
    YES = {"second brain, pause": ("pause", ""),
           "pause second brain": ("pause", ""),
           "Hey Jarvis, pause the second brain.": ("pause", ""),
           "second brain, stop watching my screen for a bit": ("pause", ""),
           "tell second brain to pause": ("pause", ""),
           "resume second brain": ("resume", ""),
           "second brain, start watching again": ("resume", ""),
           "second brain, search for terminal growth": ("search", "terminal growth"),
           "search my notes for terminal growth": ("search", "terminal growth"),
           "search second brain for WACC 10.5 percent": ("search", "WACC 10.5 percent"),
           "Search what I've read about DCF models.": ("search", "DCF models"),
           "find terminal growth in my notes": ("search", "terminal growth"),
           "search for exit multiples, second brain": ("search", "exit multiples"),
           "second brain, clear": ("clear", ""),
           "clear the second brain panel": ("clear", ""),
           "second brain, clear all the cards": ("clear", ""),
           "second brain, bring them back": ("bring_back", ""),
           "second brain, undo that": ("bring_back", ""),
           "second brain, show me": ("show_me", ""),
           "second brain, show me the newest suggestion": ("show_me", ""),
           "second brain, open the note": ("open_note", ""),
           "open second brain's note": ("open_note", "")}
    # Not for it: media, web search, timers / clipboard / Outlook / tasks, other files.
    NO = ["pause", "resume", "pause the video", "resume Spotify", "stop watching",
          "search for terminal growth", "google terminal growth",
          "search the web for second brain apps", "clear", "clear the timer",
          "clear my clipboard", "clear completed tasks in Outlook", "clear notifications",
          "show me", "show me the weather", "open the note", "open notepad",
          "open my notes", "open the file", "bring it back", "undo that", "point at it",
          "take a break", "pause for a second", "I paused second brain earlier",
          "second brain, search for terminal growth on google"]

    def check(self, said, tool, args, multi=False, answering=False):
        return brain.sanity_check(said, tool, args, multi=multi, answering=answering)

    def test_clear_requests(self):
        for said, (action, text) in self.YES.items():
            want = (self.C, {"action": action, "text": text})
            self.assertEqual(sb.intent(said), want, said)
            # Whatever the model picked, the words decide.
            for tool, args in ((self.C, {"action": action, "text": text}),
                               ("second_brain_ask", {"text": said}),
                               ("media", {"action": "pause"}),
                               ("web_search", {"query": said}),
                               ("ignore", {})):
                self.assertEqual(self.check(said, tool, args), want, f"{said} / {tool}")

    def test_not_for_it(self):
        for said in self.NO:
            self.assertNotEqual((sb.intent(said) or ("",))[0], self.C, said)
            # The model choosing a panel button anyway: ignored (a design rule).
            for action in sb.CONTROL_ACTIONS:
                out = self.check(said, self.C, {"action": action, "text": "terminal growth"})
                self.assertNotEqual(out[0], self.C, f"{said} / {action}")
            # And the model's own choice for them is left alone (said to Second Brain,
            # "..., search for X on Google" stays an ask, as before).
            out = sb.route(said, "media", {"action": "pause"})
            if "second brain" in said.lower():
                self.assertNotEqual((out or ("",))[0], self.C, said)
            else:
                self.assertIsNone(out, said)

    def test_stop_start_ask_do_keep_their_meaning(self):
        self.assertEqual(sb.intent("stop second brain"), ("stop_second_brain", {}))
        self.assertEqual(sb.intent("open second brain"), ("start_second_brain", {}))
        self.assertEqual(sb.intent("second brain, what do you think"),
                         ("second_brain_ask", {"text": "what do you think"}))
        self.assertEqual(sb.intent("second brain implement that"),
                         ("second_brain_do", {"which": 0}))

    def test_search_with_nothing_asks(self):
        for said in ("second brain, search", "search my notes"):
            self.assertEqual(sb.intent(said), ("ask", {"question": sb.ASK_SEARCH}), said)

    def test_one_of_several_actions(self):
        said = "pause second brain and play Kesariya on Spotify"
        self.assertEqual(self.check(said, self.C, {"action": "pause", "text": ""}, multi=True),
                         (self.C, {"action": "pause", "text": ""}))
        self.assertIsNone(sb.route(said, "spotify_play", {"query": "Kesariya"}, multi=True))
        said = "search my notes for terminal growth and open Excel"
        self.assertEqual(self.check(said, self.C, {"action": "search",
                                                   "text": "terminal growth"}, multi=True),
                         (self.C, {"action": "search", "text": "terminal growth"}))

    def test_an_answer_to_jarvis_question(self):
        out = self.check("terminal growth", self.C, {"action": "search",
                                                     "text": "terminal growth"},
                         answering=True)
        self.assertEqual(out, (self.C, {"action": "search", "text": "terminal growth"}))


class RegisteredTest(unittest.TestCase):
    def test_everywhere(self):
        from jarvis import cloud_brain, confirm, learnlocal, pace, vocab
        names = {s["name"] for s in SPECS if not s.get("internal")}
        claude = {t["name"] for t in cloud_brain.claude_tools()}
        for n in sb.TOOLS:
            self.assertIn(n, names)
            self.assertIn(n, claude)
            self.assertIn(n, brain.EVIDENCE)
            self.assertIn(n, learnlocal.NEVER_LOCAL)
        self.assertIn("Second Brain", vocab.APP_NAMES)
        self.assertIn("start_second_brain", pace.STARTS)
        self.assertTrue(confirm.same_action("stop_second_brain", {}, "stop_second_brain", {}))
        self.assertIn("second_brain_ask", brain.system_prompt({}))
        self.assertIn("second_brain_control", sb.TOOLS)
        self.assertIn("second_brain_control", pace.STARTS)
        self.assertIn("second_brain_control", brain.system_prompt({}))


class AppTest(unittest.TestCase):
    """The feed in app._decide_and_act, the second hearing's "Turn off." and shutdown."""

    def app(self, decided):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.cfg = {"commands": {"mode": "model"}, "general": {"stop_word": "terminate"},
                 "overlay": {"hold_ms": 0}, "agent": {}}
        a.overlay, a.memory = mock.Mock(), mock.Mock()
        a.tools = mock.Mock()
        a.tools.plan.side_effect = lambda name, args: Plan("x", lambda: None)
        a.brain = mock.Mock()
        a.lane = None
        a._cancel = threading.Event()
        a._duck, a._pending, a.follow_up, a._ctx = None, None, None, None
        a.dry_run = False
        a._context_now = lambda: None
        a._names_from_context = lambda now: None
        a._ask_brain = mock.Mock(return_value=decided)
        a._pace = lambda *x: (0.0, 0.0)
        a._run_plan = mock.Mock(return_value=None)
        a._take_agent_report = lambda e: None
        a._starts_media = lambda *x: False
        a._resume_after = lambda *x: False
        a._ran = lambda *x, **k: None
        a._flash = mock.Mock()
        a.shutdown = mock.Mock()
        return a

    def run_one(self, text, decided, meta=None):
        a = self.app(decided)
        with mock.patch.object(sb, "feed", return_value=True) as feed, \
                mock.patch("jarvis.app.time.sleep"):
            a._decide_and_act(text, 0.0, None, {}, meta or {})
        return a, feed

    def test_fed_once_for_a_command(self):
        _, feed = self.run_one("play Kesariya on Spotify", ("spotify_play", {"query": "Kesariya"}))
        feed.assert_called_once_with("play Kesariya on Spotify")

    def test_not_fed(self):
        cases = [("Happy new year", ("ignore", {}), {}),                     # a false wake
                 ("play Kesariya", ("spotify_play", {"query": "Kesariya"}), {"unsure": True}),
                 ("ask second brain why", ("second_brain_ask", {"text": "why"}), {}),
                 ("second brain implement that", ("second_brain_do", {"which": 0}), {}),
                 ("second brain, pause", ("second_brain_control",
                                          {"action": "pause", "text": ""}), {}),
                 ("terminate", ("media", {"action": "pause"}), {})]
        for text, decided, meta in cases:
            _, feed = self.run_one(text, decided, meta)
            feed.assert_not_called()

    def test_control_words_not_fed_twice(self):
        from jarvis import app as app_mod
        steps = {"steps": [{"tool": "second_brain_control",
                            "args": {"action": "search", "text": "WACC"}},
                           {"tool": "media", "args": {"action": "pause"}}]}
        with mock.patch.object(sb, "feed", return_value=True) as feed:
            self.assertFalse(app_mod.Jarvis._feed_second_brain(
                "search my notes for WACC and pause", "steps", steps, {}))
            self.assertFalse(app_mod.Jarvis._feed_second_brain(
                "clear the second brain panel", "second_brain_control",
                {"action": "clear", "text": ""}, {}))
        feed.assert_not_called()

    def test_second_hearing_turn_off_never_shuts_jarvis_down(self):
        a, _ = self.run_one("turn off second brain", ("stop_second_brain", {}),
                            {"alt": "Turn off."})
        a.shutdown.assert_not_called()
        a._ask_brain.assert_called_once()
        a.tools.plan.assert_called_with("stop_second_brain", {})
        # Without Second Brain in the words, the old safety rule still holds.
        a, _ = self.run_one("turn of", ("ignore", {}), {"alt": "Turn off."})
        a._ask_brain.assert_not_called()
        a.tools.plan.assert_called_with("jarvis_shutdown", {})

    def test_shutdown_closes_second_brain(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._stopping = False
        a.overlay = mock.Mock()
        a.ducker = None
        a.listener = a.brain = a.whisper = None
        with mock.patch.object(sb, "stop", return_value=True) as stop, \
                mock.patch.object(app_mod.time, "sleep"), \
                mock.patch.object(app_mod.threading, "Timer") as timer, \
                mock.patch("jarvis.games.stop"):
            a.shutdown()
        stop.assert_called_once_with()
        timer.assert_called_once()              # the exit timer (faked: no real exit)


# ---- 2026-11-20 (owner: "Build the hey jarvis note this thing ... day and week in review,
# and presenter mode and model tour"): four more second_brain_control actions.

C = "second_brain_control"


class NoteTest(Base):
    """ "Hey Jarvis, note this": his words exactly, only while Second Brain runs unless
    he names it; never Jarvis's own remember, tasks or reminders."""
    running = True
    YES = {"note this": "",
           "Hey Jarvis, note this.": "",
           "note this: this is why the multiple re-rated": "this is why the multiple re-rated",
           "note this, this is why the multiple re-rated": "this is why the multiple re-rated",
           "Note that the WACC is 10.5 percent.": "the WACC is 10.5 percent.",
           "note this down": "",
           "note down that beta looks too high": "beta looks too high",
           "make a note of this": "",
           "make a note: check the terminal growth rate": "check the terminal growth rate",
           "take a note that Infosys guided lower": "Infosys guided lower",
           "jot this down": "",
           "note to self, ask Rohan about the comps": "to self, ask Rohan about the comps",
           "note this is why margins fell": "this is why margins fell",
           "second brain, note this": "",
           "note this in second brain": "",
           "save this to my notes": "",
           "Second brain, note that the client wants a 3 year view":
               "the client wants a 3 year view",
           "tell second brain to note this": ""}
    NAMED = ["second brain, note this", "note this in second brain",
             "Second brain, note that the client wants a 3 year view",
             "tell second brain to note this"]
    NO = ["remember that I parked on level 2", "note down a task to call Mom",
          "make a note to call Mom tomorrow", "remind me to note the numbers",
          "play Mom's voice note", "open the note", "open my notes",
          "I need to note that down later", "noted", "notes", "add a task to note the comps",
          "note call Mom on my to-do list"]

    def check(self, said, tool, args, multi=False, answering=False):
        return brain.sanity_check(said, tool, args, multi=multi, answering=answering)

    def test_his_words_exactly(self):
        for said, words in self.YES.items():
            want = (C, {"action": "note", "text": words})
            self.assertEqual(sb.intent(said), want, said)
            for tool, args in ((C, {"action": "note", "text": words}),
                               ("remember", {"text": said, "kind": "fact"}),
                               ("second_brain_ask", {"text": said}),
                               ("ignore", {}), ("answer", {"text": "ok"})):
                self.assertEqual(self.check(said, tool, args), want, f"{said} / {tool}")

    def test_only_while_running_unless_named(self):
        self.fake.running = False
        sb._forget()
        for said in self.YES:
            got = sb.intent(said)
            if said in self.NAMED:
                self.assertEqual((got or ("",))[0], C, said)
            else:
                self.assertNotEqual((got or ("",))[0], C, said)

    def test_off_the_model_choice_falls_back_to_jarvis_own_note(self):
        self.fake.running = False
        sb._forget()
        self.assertEqual(self.check("note that the meeting moved to 5", C,
                                    {"action": "note", "text": "the meeting moved to 5"}),
                         ("remember", {"text": "the meeting moved to 5", "kind": "fact"}))
        # Nothing to keep: the box says Second Brain isn't on.
        self.assertEqual(self.check("note this", C, {"action": "note", "text": ""}),
                         (C, {"action": "note", "text": ""}))
        # And the model's own choice for "note that ..." is left alone.
        self.assertIsNone(sb.route("note that the meeting moved to 5", "remember",
                                   {"text": "the meeting moved to 5", "kind": "fact"}))

    def test_never_steals_remember_tasks_or_reminders(self):
        for said in self.NO:
            self.assertNotEqual((sb.intent(said) or ("",))[0], C, said)
            out = self.check(said, C, {"action": "note", "text": said})
            self.assertNotEqual(out, (C, {"action": "note", "text": said}), said)
        self.assertEqual(self.check("remember that I parked on level 2", "remember",
                                    {"text": "I parked on level 2", "kind": "fact"}),
                         ("remember", {"text": "I parked on level 2", "kind": "fact"}))
        from jarvis import guardian
        self.assertIsNotNone(guardian.adds("note down a task to call Mom"))

    def test_a_password_is_never_noted(self):
        from jarvis.agent import HARD_MSG
        for said in ("note this: my wifi password is hunter2",
                     "second brain, note that the OTP is 4411"):
            self.assertEqual(self.check(said, C, {"action": "note", "text": said}),
                             ("answer", {"text": HARD_MSG}), said)

    def test_one_of_several_actions_keeps_the_models_words(self):
        said = "note this and pause the music"
        self.assertEqual(self.check(said, C, {"action": "note", "text": ""}, multi=True),
                         (C, {"action": "note", "text": ""}))
        self.assertEqual(self.check("note that beta is high and open Excel", C,
                                    {"action": "note", "text": "beta is high"}, multi=True),
                         (C, {"action": "note", "text": "beta is high"}))

    def test_the_line_and_the_box(self):
        p = self.tools().plan(C, {"action": "note", "text": "  the WACC  is 10.5 percent "})
        self.assertEqual(p.label, "Second Brain  ·  note: the WACC is 10.5 percent")
        self.assertEqual(p.run(), "Noted in Second Brain.")
        self.heard.unlink()
        p = self.tools().plan(C, {"action": "note"})
        self.assertEqual(p.label, "Second Brain  ·  note what's on screen")
        self.assertEqual(p.run(), "Noted what's on your screen in Second Brain.")
        self.assertEqual([(r["kind"], r["text"]) for r in self.lines()], [("note", "")])
        self.fake.running = False
        self.assertEqual(self.tools().plan(C, {"action": "note", "text": "x"}).run(), sb.NOT_ON)


class ReviewTourPresenterWordsTest(unittest.TestCase):
    """Day / week in review, the model tour and presenter mode: their own words only; a
    plain "review" or "presenter" never fires."""
    YES = {"my day in review": ("review", "day"),
           "show me my week in review": ("review", "week"),
           "review my day": ("review", "day"),
           "recap my week": ("review", "week"),
           "Hey Jarvis, review my week.": ("review", "week"),
           "weekly review": ("review", "week"),
           "second brain, day in review": ("review", "day"),
           "second brain, review": ("review", "day"),
           "week in review in second brain": ("review", "week"),
           "start the model tour": ("tour", ""),
           "Hey Jarvis, start the model tour.": ("tour", ""),
           "model tour": ("tour", ""),
           "walk them through the model": ("tour", ""),
           "walk us through the DCF model": ("tour", ""),
           "give them a tour of the model": ("tour", ""),
           "second brain, start the tour": ("tour", ""),
           "presenter mode on": ("presenter", "on"),
           "turn on presenter mode": ("presenter", "on"),
           "start presenter mode": ("presenter", "on"),
           "presenter mode off": ("presenter", "off"),
           "exit presenter mode": ("presenter", "off"),
           "turn presenter mode off": ("presenter", "off"),
           "presenter mode": ("presenter", ""),
           "second brain, presentation mode on": ("presenter", "on")}
    NO = ["review this email", "read the reviews", "write a review of this movie",
          "who is the presenter", "open the presenter view", "make me the presenter",
          "presentation mode", "turn on presentation mode", "how was my day",
          "what did I do today", "take a tour of the city", "walk me through this",
          "show me the model", "the model is wrong", "start the presentation",
          "tour dates for Coldplay", "review", "presenter"]

    def check(self, said, tool, args, multi=False):
        return brain.sanity_check(said, tool, args, multi=multi)

    def test_their_words(self):
        for said, (action, text) in self.YES.items():
            want = (C, {"action": action, "text": text})
            self.assertEqual(sb.intent(said), want, said)
            for tool, args in ((C, {"action": action, "text": text}),
                               (C, {"action": action, "text": ""}),
                               ("screen_task", {"goal": said, "app": ""}),
                               ("app_control", {"app": "brave", "action": "full_screen"}),
                               ("ignore", {})):
                self.assertEqual(self.check(said, tool, args), want, f"{said} / {tool}")

    def test_not_for_it(self):
        for said in self.NO:
            self.assertNotEqual((sb.intent(said) or ("",))[0], C, said)
            for action in ("review", "tour", "presenter", "note"):
                out = self.check(said, C, {"action": action, "text": ""})
                self.assertNotEqual(out[0], C, f"{said} / {action}")

    def test_one_of_several_actions(self):
        self.assertEqual(self.check("presenter mode on and open Excel", C,
                                    {"action": "presenter", "text": "on"}, multi=True),
                         (C, {"action": "presenter", "text": "on"}))
        self.assertEqual(self.check("review my week and pause the music", C,
                                    {"action": "review", "text": "day"}, multi=True),
                         (C, {"action": "review", "text": "week"}))
        self.assertIsNone(sb.route("presenter mode on and open Excel", "open_app",
                                   {"name": "Excel"}, multi=True))

    def test_registered(self):
        prompt = brain.system_prompt({})
        for words in ('"note this"', "in review", "model tour", "presenter mode"):
            self.assertIn(words, prompt)
        spec = next(s for s in SPECS if s["name"] == C)
        for action in ("note", "review", "tour", "presenter"):
            self.assertIn(action, spec["parameters"]["action"]["enum"])
            self.assertIn(action, brain.EVIDENCE[C].split())


class ReviewTourPresenterPlanTest(Base):
    running = True

    def run_one(self, args):
        self.heard.unlink(missing_ok=True)
        p = self.tools().plan(C, args)
        out = p.run()
        self.assertNotIsInstance(out, Confirm)          # no "allowed, allowed"
        return p.label, out, [(r["kind"], r["text"]) for r in self.lines()]

    def test_lines_and_box(self):
        self.assertEqual(self.run_one({"action": "review", "text": "day"}),
                         ("Second Brain  ·  day in review",
                          "Your day in review is coming up in Second Brain.",
                          [("review", "day")]))
        self.assertEqual(self.run_one({"action": "review", "text": "Week"})[2],
                         [("review", "week")])
        self.assertEqual(self.run_one({"action": "review"})[2], [("review", "day")])
        self.assertEqual(self.run_one({"action": "tour", "text": "stray"}),
                         ("Second Brain  ·  model tour",
                          "Starting the model tour in Second Brain.", [("tour", "")]))
        self.assertEqual(self.run_one({"action": "presenter", "text": "ON"}),
                         ("Second Brain  ·  presenter mode on", "Presenter mode on.",
                          [("presenter", "on")]))
        self.assertEqual(self.run_one({"action": "presenter", "text": "off"})[1:],
                         ("Presenter mode off.", [("presenter", "off")]))
        self.assertEqual(self.run_one({"action": "presenter", "text": "maybe"}),
                         ("Second Brain  ·  presenter mode switch",
                          "Switching presenter mode.", [("presenter", "")]))


class QuickLaneTest(unittest.TestCase):
    """25 Dec 2026: "Start Second Brain" waited 3-4 s for Claude."""

    def test_the_whole_sentence_only(self):
        from jarvis import quicklane as q
        control = "second_brain_control"
        for text, alt, want in [
                ("Start Second Brain.", "Start second brain.", ("start_second_brain", {})),
                ("Boot up second brain", None, ("start_second_brain", {})),
                ("Close my second brain.", "Close my second dream.", ("stop_second_brain", {})),
                ("Turn second brain off", None, ("stop_second_brain", {})),
                ("Pause Second Brain.", None, (control, {"action": "pause", "text": ""})),
                ("Review my week.", None, (control, {"action": "review", "text": "week"})),
                ("Search my notes for red kettles", None,
                 (control, {"action": "search", "text": "red kettles"})),
                ("Close my second brain.", "Close my second tab.", None),
                ("Close my second brain.", "Open my second brain.", None),
                ("Close my second screen", None, None),
                ("Close second brain notes", None, None),
                ("Delete my notes", None, None), ("Clear my notes", None, None),
                ("Don't close second brain", None, None),
                ("I should start second brain later", None, None),
                ("Pause second brain and open Brave", None, None),
                ("Review this email", None, None),
                ("Second brain, note that the rent is due", None, None)]:
            with self.subTest(text=text, alt=alt):
                self.assertEqual(q.decide(text, alt), want)


if __name__ == "__main__":
    unittest.main()
