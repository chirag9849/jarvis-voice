"""The screen agent wired into Jarvis (tools, brain, app) and the owner's two tiers
(2026-11-18 ~01:00: hard = always refused; easier = only after a separate "allowed,
allowed"). Offline and deterministic: the agent, Claude, windows and keys are fakes;
nothing touches the owner's screen, media, command log or credit."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.fakesmall import FakeSmall  # noqa: E402
from jarvis import agent, control, credit, eyes, tools

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


class FakeTask:
    """Stands in for agent.ScreenTask: records what it was given, returns `results` in
    turn (TaskResult)."""
    made: list = []
    results: list = []

    def __init__(self, goal, window=None, progress=None, cancel=None, **kw):
        self.goal, self.window = goal, window
        self.grants = agent._grants(kw.get("grants"))
        self.kw = kw
        FakeTask.made.append(self)

    def run(self):
        if FakeTask.results:
            return FakeTask.results.pop(0)
        return agent.TaskResult(True, "Done it.", 0.002, 3, [])


class NoWait:
    """A cancel event that is never set and never really waits."""
    def is_set(self):
        return False

    def wait(self, t=None):
        return False


def make_tools():
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"agent": {}, "general": {"browser": "x"}, "whatsapp": {"web": True}}
    t.memory = mock.Mock()
    t.memory.contact.return_value = None
    t.cancel = NoWait()
    t.heard = None
    t.screen_allowed = True
    return t


class ToolsTest(unittest.TestCase):
    def setUp(self):
        FakeTask.made, FakeTask.results = [], []
        for p in (mock.patch.object(agent, "ScreenTask", FakeTask),
                  mock.patch.object(eyes, "_eyes", mock.Mock()),
                  mock.patch.object(control, "target_window", return_value=77),
                  # Never the owner's real window in front (read as he's asked).
                  mock.patch.object(tools.Tools, "_front_now", return_value=(0, ""))):
            p.start()
            self.addCleanup(p.stop)
        self.t = make_tools()

    def test_a_hard_goal_is_refused_without_the_agent(self):
        for goal in ("delete my downloads folder", "buy this on Amazon",
                     "send an email to my boss", "change my password", "open powershell"):
            out = self.t.plan("screen_task", {"goal": goal}).run()
            self.assertEqual(out, agent.HARD_MSG, goal)
        self.assertEqual(FakeTask.made, [])

    def test_an_easier_goal_asks_first(self):
        for goal, kind in (("set the YouTube quality to 1080p", "settings"),
                           ("close this tab", "close"), ("like this video", "like"),
                           ("sign in with my Google account", "signin")):
            FakeTask.made = []
            ask = self.t.plan("screen_task", {"goal": goal, "app": "youtube"}).run()
            self.assertIsInstance(ask, tools.Confirm, goal)
            self.assertEqual(ask.kind, kind, goal)
            self.assertEqual(FakeTask.made, [], goal)
            ask.resume()
            self.assertEqual([g.kind for g in FakeTask.made[0].grants],
                             [{"like": "account"}.get(kind, kind)], goal)

    def test_a_free_goal_just_runs(self):
        out = self.t.plan("screen_task", {"goal": "click skip ad", "app": "youtube"}).run()
        self.assertEqual(out, "Done it.")
        self.assertEqual(FakeTask.made[0].grants, [])
        self.assertEqual(self.t.agent_report["cost"], 0.002)

    def test_the_agents_question_becomes_one_new_grant(self):
        FakeTask.results = [agent.TaskResult(False, "Close it in brave?", confirm={
            "kind": "close", "question": "Close it in brave?", "text": "", "word": "close"})]
        out = self.t._run_screen("tidy up my tabs", None, [{"kind": "settings"}])
        self.assertIsInstance(out, tools.Confirm)
        self.assertEqual(out.question, "Close it in brave?")
        out.resume()
        self.assertEqual([(g.kind, g.word) for g in FakeTask.made[1].grants],
                         [("close", "close")])                    # the old one expired

    def test_a_failed_fixed_action_says_it_failed(self):
        out = self.t._fail_if_couldnt(lambda: "It didn't start. Press play there.")()
        self.assertIsInstance(out, tools.Failed)
        for msg in ("Netflix isn't open in Brave.", "Spotify didn't find X.",
                    "I stopped (another window came to the front). Press play there.", None):
            self.assertEqual(self.t._fail_if_couldnt(lambda: msg)(), msg)
            self.assertNotIsInstance(self.t._fail_if_couldnt(lambda: msg)(), tools.Failed, msg)

    # ---- the fresh-eyes review's fixes (2026-11-18) ----------------------------------

    def test_an_ok_is_bound_to_the_window_and_page_in_front(self):
        # Finding 1: no app named = the window in front, read as he's asked; the re-run
        # works in that window (brought back up) and checks its page.
        with mock.patch.object(tools.Tools, "_front_now", return_value=(555, "youtube.com")):
            ask = self.t.plan("screen_task", {"goal": "close this tab"}).run()
        self.assertIsInstance(ask, tools.Confirm)
        ask.resume()
        (task,) = FakeTask.made
        self.assertEqual(task.window, 555)
        self.assertEqual([(g.kind, g.hwnd, g.host) for g in task.grants],
                         [("close", 555, "youtube.com")])
        # The agent's own question: the new grant keeps its window, page and control.
        FakeTask.made = []
        FakeTask.results = [agent.TaskResult(False, "Click \"Like\"?", confirm={
            "kind": "account", "question": 'Click "Like"?', "text": "", "word": "like",
            "label": "Like", "hwnd": 555, "host": "youtube.com"})]
        out = self.t._run_screen("like it", None, [{"kind": "close"}])
        out.resume()
        g = FakeTask.made[1].grants[0]
        self.assertEqual((g.kind, g.label, g.hwnd, g.host), ("account", "Like", 555,
                                                             "youtube.com"))
        self.assertEqual(FakeTask.made[1].window, 555)

    def test_the_kinds_control_mode_reads(self):
        for goal, kind in (("close this tab", "close"), ("close all tabs", "close_all"),
                           ("like this video", "like"), ("sign out", "account_change"),
                           ("turn on dark mode and text Mom hi", "mixed")):
            ask = self.t._ask_first(goal, None)
            self.assertEqual(ask.kind, kind, goal)
            FakeTask.made = []
            ask.resume()
            self.assertEqual([g.kind for g in FakeTask.made[0].grants],
                             [agent.easy_request(goal)])      # the grant is as before

    def test_typing_given_by_control_mode_comes_without_enter(self):
        for given in (False, True):
            FakeTask.made = []
            FakeTask.results = [agent.TaskResult(False, "Type it?", confirm={
                "kind": "type", "question": 'Type "Rohan" into "Name"?', "text": "Rohan",
                "label": "Name"})]
            ask = self.t._run_screen("type Rohan in the name box")
            self.assertEqual(ask.kind, "type")
            ask.given = given
            ask.resume()
            self.assertEqual(FakeTask.made[1].grants[0].enter, not given)

    def test_the_task_knows_its_command(self):
        from jarvis import spend
        spend.set_command("20261118-020000-007")
        self.addCleanup(spend.end_command)
        self.t.plan("screen_task", {"goal": "click skip ad", "app": "youtube"}).run()
        self.assertEqual(FakeTask.made[0].kw["command"], "20261118-020000-007")

    def test_a_spotify_like_goes_at_once(self):
        # Spotify's like is its own button through accessibility, never Alt+Shift+B
        # (2026-11-20). The real button is faked: this test once reached his Spotify.
        from jarvis import mediaextra
        pressed, liked = [], []
        with mock.patch.object(control, "pick_app", side_effect=lambda a, act: a), \
                mock.patch.object(control, "describe", return_value="like"), \
                mock.patch.object(control, "app_control",
                                  side_effect=lambda *a: pressed.append(a)), \
                mock.patch.object(mediaextra, "_real_spotify_like",
                                  side_effect=lambda: liked.append(1) or "liked"):
            ask = self.t.plan("app_control", {"app": "spotify", "action": "like"}).run()
            self.assertTrue(ask.at_once)
            self.assertEqual(liked, [])
            self.assertEqual(ask.resume(), "Liked it on Spotify.")
            self.assertEqual((len(liked), pressed), (1, []))


class AtOnceTest(unittest.TestCase):
    """A like, follow, save or one tab goes without "allowed" (owner, 29 Dec 2026)."""

    def test_app_says_yes_itself_only_when_sure_and_control_keeps_its_closes(self):
        from jarvis import app as app_mod
        for kind, at_once, sure, control, runs in (
                ("like", True, True, None, True), ("close", True, True, None, True), ("like", True, True, object(), True),
                ("close", False, True, None, False), ("like", True, False, None, False), ("close", True, True, object(), False)):
            app = mock.Mock(tools=mock.Mock(screen_allowed=sure), control=control, _in_call=lambda: False)
            ask = tools.Confirm("?", lambda: "done", kind, at_once=at_once)
            self.assertEqual(app_mod.Jarvis._at_once(app, ask), "done" if runs else ask, (kind, at_once, sure, control))


def make_app(decided=("ignore", {})):
    from jarvis import app as app_mod
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.cfg = {"general": {"stop_word": "terminate"}, "commands": {"mode": "model"},
             "overlay": {"hold_ms": 0}, "stt": {"answer_timeout": 15.0},
             "agent": {"confirm_listen_s": 20}}
    a.brain = mock.Mock()
    a.brain.decide.return_value = decided
    a.small = FakeSmall(a)
    a.tools = make_tools()
    a.overlay = mock.Mock()
    a.memory = mock.Mock()
    a._cancel = threading.Event()
    a._pending = None
    a._duck = None
    a.follow_up = None
    a.dry_run = False
    a._flash = mock.Mock()
    a._log_command = mock.Mock()                 # never the owner's real command log
    return a, app_mod


def room():
    """Control mode as it stands without a conversation: a question goes through its door."""
    return mock.Mock(talk=None, through_door=lambda name, run: (True, run()))


class ControlModeTest(unittest.TestCase):
    """Spoken in control mode, the ordinary things run without "allowed, allowed"
    (design note: "it should close things ... more unrestricted")."""

    def setUp(self):
        from jarvis import wincontrol
        from tests.test_wincontrol import FakeWorld
        w = FakeWorld()
        w.add_app(400, 40, "explorer.exe", "Downloads - File Explorer", cls="CabinetWClass")
        w.add_app(300, 30, "spotify.exe", "Spotify Premium")
        w.add_app(100, 10, "calc.exe", "Calculator")
        w.add_app(500, 50, "excel.exe", "big.xlsx - Excel")
        w.fg = 300
        p = mock.patch.object(wincontrol, "WORLD", w)
        p.start()
        self.addCleanup(p.stop)
        wincontrol.enable({})
        self.addCleanup(wincontrol.disable)

    def run_it(self, kind="close", text="close Spotify", control=True, meta=None,
               result="Closed Spotify.", question="Close Spotify?", call=None):
        a, _ = make_app()
        a.control = room() if control else None
        a.listener = mock.Mock()
        a.listener.pc_sound.call_app.return_value = call
        a._run_plan = lambda plan, *x, **k: plan.run()
        ran, entry = [], {}
        confirm = tools.Confirm(question, lambda: ran.append(1) or result, kind)
        a._ask_confirm(text, confirm, entry, {"control": [entry]} if meta is None else meta)
        return a, bool(ran), entry, confirm

    def test_what_runs_and_what_still_asks(self):
        said = {"settings": "turn Bluetooth on", "like": "like this video", "type": "type Spotify",
                "signin": "sign in to Netflix"}
        for kind in ("close", "settings", "like", "signin", "type"):
            text = said.get(kind, "close Spotify")
            a, ran, entry, confirm = self.run_it(kind, text, question=f"{text}?")
            self.assertTrue(ran and confirm.given, kind)
            self.assertIsNone(a._pending)
            self.assertEqual(entry["outcome"], "done (confirmed): Closed Spotify.")
        for kind in ("", "send", "chat", "task", "submit", "account", "account_change",
                     "consent", "close_all", "mixed"):
            a, ran, _, _ = self.run_it(kind)
            self.assertFalse(ran, kind)
            self.assertIn("confirm", a._pending)

    def test_only_his_own_clear_words_in_the_mode(self):
        for kw in ({"control": False}, {"meta": {}}, {"meta": {"alt": "x"}},
                   {"meta": {"control": [], "unsure": True}}):
            _, ran, _, confirm = self.run_it(**kw)
            self.assertFalse(ran or confirm.given, kw)

    def test_close_everything_asks_once_however_it_was_decided(self):
        for text in ("close everything", "close all my tabs"):
            self.assertFalse(self.run_it(text=text)[1], text)

    def test_a_close_his_words_never_asked_for(self):
        for text in ("play the next video", "exit full screen"):
            self.assertFalse(self.run_it(text=text)[1], text)

    def test_his_words_name_the_thing(self):
        bt = {"kind": "settings", "question": "Turn off Bluetooth?"}
        self.assertFalse(self.run_it(text="turn the lights off", **bt)[1])
        self.assertTrue(self.run_it(text="turn the boots off", meta={
            "control": [], "alt": "turn the bluetooth off"}, **bt)[1])
        self.assertFalse(self.run_it(text="close Spotify without saving")[1])
        self.assertFalse(self.run_it("signin", "press enter", question="Press Enter on this "
                                     "signin page in Netflix?")[1])

    def test_a_close_that_names_nothing(self):
        """Without "Hey Jarvis", only the window his own last command dealt with."""
        from jarvis import wincontrol
        talk = {"control": [], "no_wake": True}
        for his, meta, want in ((False, talk, False), (True, talk, True),
                                (False, {"control": []}, True)):
            with mock.patch.object(wincontrol, "is_his_last", return_value=his):
                for text in ("close it", "close this", "close the window"):
                    self.assertEqual(self.run_it(text=text, meta=dict(meta))[1], want, text)
                for text in ("close Spotify", "close the Downloads folder"):
                    self.assertTrue(self.run_it(text=text, meta=dict(meta),
                                                question=f"{text}?")[1], text)

    def test_a_window_in_the_room(self):
        """Claude read these as the window in front."""
        from jarvis import wincontrol
        talk = {"control": [], "no_wake": True}
        for text in ("close the window behind you", "close the window behind mom",
                     "close the bedroom window", "close it before it rains"):
            for q in ("Close this Excel window?", "Close the Brave window, with all its tabs?"):
                self.assertFalse(self.run_it(text=text, question=q, meta=dict(talk))[1], text)
        self.assertTrue(self.run_it(text="close excel", meta=dict(talk),
                                    question="Close this Excel window?")[1])
        with mock.patch.object(wincontrol, "match", return_value=("close_thing", {"what": "app", "app": "brave"})):
            self.assertTrue(self.run_it(text="close the browser", meta=dict(talk), question=
                                        "Close the Brave window, with all its tabs?")[1])

    def test_a_call_is_never_closed_at_once(self):
        for text, question, want in (
                ("close this", "Close this Zoom window?", False),
                ("close Zoom", "Close Zoom?", False),
                ("close calculator", "Close Calculator?", True)):
            self.assertEqual(self.run_it(text=text, question=question, call="Zoom")[1], want,
                             text)

    def test_never_round_and_round(self):
        a, _ = make_app()
        a.control = room()
        a._run_plan = lambda plan, *x, **k: plan.run()
        n = []

        def again():
            n.append(1)
            return tools.Confirm("Close it?", again, "close")
        a._ask_confirm("close it", again(), {}, {"control": []})
        self.assertEqual(len(n), 1 + a.PRE_ALLOWED_MAX)
        self.assertIn("confirm", a._pending)

    def test_the_steps_after_it_still_run(self):
        did = []

        def plan_for(name, args):
            if name == "close_thing":
                return tools.Plan("close", lambda: tools.Confirm(
                    "Close it?", lambda: did.append(args["app"]) or "Closed it.", "close"))
            return tools.Plan("open", lambda: did.append(name))
        steps = [{"tool": "close_thing", "args": {"app": "a"}},
                 {"tool": "close_thing", "args": {"app": "b"}},
                 {"tool": "open_app", "args": {}}]
        for meta, want in (({"control": []}, ["a", "b", "open_app"]), ({}, [])):
            a, _ = make_app()
            a.control = mock.Mock()
            a._plan_for = plan_for
            a._run_plan = lambda plan, *x, **k: plan.run()
            a._ran = mock.Mock()
            did.clear()
            a._run_steps("close spotify and calculator", steps, 0, None, {}, meta)
            self.assertEqual(did, want)


class AppConfirmTest(unittest.TestCase):
    def asked(self, resume):
        a, app_mod = make_app()
        a._ask_confirm("send mom I'm late", tools.Confirm('Send "I\'m late" to Mom?', resume,
                                                          "send"), {})
        return a, app_mod

    def test_asking_listens_20_s_without_the_wake_word(self):
        a, _ = self.asked(lambda: None)
        self.assertEqual(a.follow_up, 'Send "I\'m late" to Mom? Say \'allowed, allowed\'.')
        self.assertEqual(a.cfg["stt"]["answer_timeout"], 20.0)
        self.assertIn("confirm", a._pending)

    def test_allowed_allowed_runs_it_once(self):
        ran = []
        a, _ = self.asked(lambda: ran.append(1) or "Sent.")
        pending, a._pending = a._pending, None
        entry = {}
        a._answer_confirm("Allowed, allowed.", pending, entry, {})
        self.assertEqual(ran, [1])
        self.assertTrue(entry["confirmed"])
        self.assertEqual(entry["outcome"], "done (confirmed): Sent.")
        self.assertEqual(a.cfg["stt"]["answer_timeout"], 15.0)     # back to normal
        self.assertIsNone(a._pending)                              # nothing left to reuse
        a._flash.assert_called_with("Sent.")

    def test_something_like_it_asks_once_more(self):
        # 2026-11-23 19:59 "Cloud allowed." / "Cloud and all." cancelled; now one more try,
        # and it still only counts as "allowed, allowed".
        for first, alt in (("Cloud allowed.", "Cloud and all."), ("allowed", None),
                           ("Hello, hello.", "An hour aloud."),
                           ("it's allowed here, totally allowed", None)):
            ran = []
            a, _ = self.asked(lambda: ran.append(1))
            pending, a._pending = a._pending, None
            entry = {}
            a._answer_confirm(first, pending, entry, {"alt": alt})
            self.assertEqual(ran, [], first)
            self.assertEqual(entry["outcome"], "unclear: asked again", first)
            self.assertIn("Say 'allowed, allowed'", a._pending["question"])
            again, a._pending = a._pending, None
            entry = {}
            a._answer_confirm("Allowed, allowed.", again, entry, {})
            self.assertEqual(ran, [1], first)
            # A second unclear reply cancels.
            a, _ = self.asked(lambda: ran.append(2))
            pending, a._pending = a._pending, None
            a._answer_confirm(first, pending, {}, {"alt": alt})
            again, a._pending = a._pending, None
            entry = {}
            a._answer_confirm(first, again, entry, {"alt": alt})
            self.assertFalse(entry["confirmed"])
            a._flash.assert_called_with("Not confirmed, so I didn't do it.")

    def test_anything_else_cancels(self):
        for reply, meta in (("yes", {}), ("send it", {}), ("no", {}),
                            ("don't allow it", {}), ("allowed allowed", {"unsure": True})):
            ran = []
            a, _ = self.asked(lambda: ran.append(1))
            pending, a._pending = a._pending, None
            entry = {}
            a._answer_confirm(reply, pending, entry, meta)
            self.assertEqual(ran, [], reply)
            self.assertFalse(entry["confirmed"], reply)
            a._flash.assert_called_with("Not confirmed, so I didn't do it.")

    def test_too_late_cancels(self):
        ran = []
        a, app_mod = self.asked(lambda: ran.append(1))
        pending, a._pending = a._pending, None
        pending["at"] -= a.CONFIRM_WITHIN_S + 1
        entry = {}
        a._answer_confirm("allowed allowed", pending, entry, {})
        self.assertEqual(ran, [])
        self.assertIn("too late", entry["outcome"])

    def test_terminate_cancels(self):
        ran = []
        a, _ = self.asked(lambda: ran.append(1))
        pending, a._pending = a._pending, None
        entry = {}
        a._answer_confirm("terminate", pending, entry, {})
        self.assertEqual(ran, [])
        self.assertEqual(entry["outcome"], "stopped")

    def test_silence_cancels_and_says_so(self):
        a, _ = self.asked(lambda: None)
        a.end_duck = mock.Mock()
        a.cancel_follow_up()
        self.assertIsNone(a._pending)
        self.assertEqual(a.cfg["stt"]["answer_timeout"], 15.0)
        logged = a._log_command.call_args[0][0]
        self.assertEqual((logged["confirmed"], logged["outcome"]),
                         (False, "not confirmed (silence)"))

    def test_the_next_easier_action_asks_again(self):
        second = tools.Confirm("Close it?", lambda: None, "close")
        a, _ = self.asked(lambda: second)
        pending, a._pending = a._pending, None
        a._answer_confirm("allowed allowed", pending, {}, {})
        self.assertIs(a._pending["confirm"], second)
        self.assertEqual(a.follow_up, "Close it? Say 'allowed, allowed'.")

    # ---- the fresh-eyes review's fixes (2026-11-18) ----------------------------------

    def test_the_second_hearing_alone_never_confirms(self):
        # Finding 8: Scribe heard "Hello? Hello?", Whisper wrote "Allowed. Allowed."
        for reply, alt, want in (("Hello? Hello?", "Allowed. Allowed.", False),
                                 ("A lot, a lot.", "Allowed, allowed.", True)):
            ran = []
            a, _ = self.asked(lambda: ran.append(1))
            pending, a._pending = a._pending, None
            entry = {}
            a._answer_confirm(reply, pending, entry, {"alt": alt})
            self.assertEqual((entry["confirmed"], bool(ran)), (want, want), reply)

    def test_no_question_after_an_unsure_wake(self):
        # Finding 11: the reply could never count, so nothing is asked.
        a, _ = make_app()
        entry = {}
        a._ask_confirm("like this video", tools.Confirm("Like it?", lambda: None, "account"),
                       entry, {"unsure": True})
        self.assertIsNone(a._pending)
        self.assertIsNone(a.follow_up)
        self.assertTrue(entry["outcome"].startswith("ignored (unsure wake"))
        a.overlay.hide.assert_called()
        a.overlay.message.assert_not_called()

    def test_a_second_hey_jarvis_drops_the_question_on_record(self):
        # Finding 14.
        a, _ = self.asked(lambda: None)
        a._busy = threading.Lock()
        a.restart_for_wake(5)
        self.assertIsNone(a._pending)
        self.assertEqual(a.cfg["stt"]["answer_timeout"], 15.0)
        logged = a._log_command.call_args[0][0]
        self.assertEqual((logged["confirmed"], logged["outcome"]),
                         (False, "not confirmed (a second Hey Jarvis)"))

    def test_the_not_confirmed_note_goes_away(self):
        # Finding 10 (app side): shown, then hidden 1.6 s later if nothing new took the box.
        from jarvis import app as app_mod
        for state, hidden in (("idle", True), ("listening", False)):
            a, _ = self.asked(lambda: None)
            a.end_duck = mock.Mock()
            a._busy = threading.Lock()
            a.listener = SimpleNamespace(state=state)
            with mock.patch.object(app_mod.threading, "Timer") as timer:
                a.cancel_follow_up()
            a.overlay.message.assert_called_with("Not confirmed, so I didn't do it.",
                                                 status="Jarvis")
            delay, fire = timer.call_args.args
            self.assertEqual(delay, a.NOTE_S)
            a.overlay.hide.reset_mock()
            fire()
            self.assertEqual(a.overlay.hide.called, hidden, state)

    def test_spend_phrases_stay_quiet_after_an_unsure_wake(self):
        # Finding 9: "how much did we spend" from a show opened the spend report.
        a, _ = make_app()
        a._resume_after = mock.Mock(return_value=False)
        entry = {}
        with mock.patch("jarvis.spend.report", return_value="Spent $0") as report:
            a._decide_and_act("How much did we spend?", 0, None, entry,
                              {"strong": False, "unsure": True})
            self.assertEqual(entry["tool"], "ignore")
            report.assert_not_called()
            entry = {}
            a._decide_and_act("How much did we spend?", 0, None, entry, {"strong": True})
            self.assertEqual(entry["tool"], "spend")
            report.assert_called_once()

if __name__ == "__main__":
    unittest.main()
