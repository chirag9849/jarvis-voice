"""jarvis.stage's journal: "undo that" / "put it back" / "change it back" right after a main
screen, sound output, volume or one-window change. Fakes only: never his real PC."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import test_stage
from jarvis import appvolume, confirm, control, extras, fastlane, livestate, pccontrol, split, \
    stage, tools
from test_habits import run, wired_app
from test_primary_monitor import Screens
from test_stage import Fake, Win

BACK = ("move_windows", {"which": "back"})
SAYS = ("Undo that.", "undo", "Put it back.", "change it back", "Hey Jarvis, undo it", "switch it back")


class World(Fake):
    def row(self, hwnd):
        w = self.w(hwnd)
        return stage.Row(w.hwnd, w.pid, w.exe, "", w.exe)


class Base(test_stage.Base):
    def setUp(self):
        super().setUp()
        self.app.control = None
        p = mock.patch.object(extras, "MODULES", tuple(m for m in REAL_MODULES if m != "telegram_link"))
        p.start()
        self.addCleanup(p.stop)
        self.use(World(Win(1, "brave.exe", "Page", 2, zoomed=True), Win(2, "claude.exe", "Claude", 1),
                       Win(3, "audacity.exe", "Audacity", 2)))
        # The sound: levels by device, the default device by role.
        self.level, self.out = {"A": 0.24, "B": 0.6}, {1: "A", 2: "C"}
        self.names = [("Desk speakers", "A"), ("Big speaker", "B"), ("Headset", "C")]
        for name, fake in (("system_volume", self.volume), ("set_outputs", lambda o: self.out.update(o)),
                           ("default_outputs", lambda roles=(1, 2): {r: self.out[r] for r in roles})):
            p = mock.patch.object(tools, name, fake)
            p.start()
            self.addCleanup(p.stop)
        self.tools = tools.Tools.__new__(tools.Tools)
        self.tools.cfg, self.tools.memory, self.tools.ducker = {"general": {}}, mock.Mock(data={}), None
        self.tools.output_devices = lambda: list(self.names)

    def volume(self, level=None):
        was = self.level[self.out[1]]
        if level is not None:
            self.level[self.out[1]] = level
        return was

    def ran(self, tool, args):
        self.world.t += 1
        self.app._last_cmd = {"tool": tool, "args": args, "at": self.world.t}

    def do(self, tool, **args):
        plan = stage.plan(tool, args) or pccontrol.plan(tool, args) or self.tools.plan(tool, args)
        said = plan.run()
        self.ran(tool, args)
        return said

    def undo(self, text="undo that"):
        self.assertEqual(extras.match(text), BACK, text)
        return self.do(*BACK[:1], **BACK[1])

    def screens(self):
        w = Screens()
        pccontrol.enable(monitors=w.monitors, set_primary=w.set_primary, front_hwnd=lambda: 5,
                         monitor_of=lambda h, m: 1, sleep=lambda s: None)
        self.addCleanup(pccontrol.disable)
        return w


REAL_MODULES = extras.MODULES


class Back(Base):
    def test_volume(self):
        for text in SAYS:
            self.do("volume", direction="set", level=80)
            self.assertEqual(self.level["A"], 0.8)
            self.assertEqual(self.undo(text), "Volume back to 24%.")
            self.assertEqual(self.level["A"], 0.24)
            self.assertIsNone(extras.match(text))            # an undo is not undone

    def test_app_volume_in_the_mixer(self):
        lvl = {"now": 0.5}

        def app_level(exes, level=None, step=0.0):
            was = lvl["now"]
            lvl["now"] = level if level is not None else was + step
            return was, lvl["now"]
        self.tools.ducker = SimpleNamespace(app_level=app_level)
        with mock.patch.object(appvolume, "set_level", side_effect=LookupError("none")):
            self.do("volume", direction="set", level=30, app="Spotify")
            self.assertEqual(self.undo(), "Spotify volume back to 50%.")
            self.assertEqual(lvl["now"], 0.5)
            self.do("volume", direction="down", app="Spotify")
            lvl["now"] = 0.9
            self.assertEqual(self.undo(), "The Spotify volume changed since, so I left it alone.")
            self.assertEqual((lvl["now"], self.level["A"]), (0.9, 0.24))

    def test_app_volume_on_its_slider(self):
        at, mixer = {"now": 70}, {"now": 0.4}

        def set_level(exes, level=None, step=0.0, prefer=""):
            was, at["now"] = at["now"], round(100 * level)
            return was, at["now"]

        def app_level(exes, level=None, step=0.0):
            was = mixer["now"]
            mixer["now"] = was if level is None else level
            return was, mixer["now"]
        self.tools.ducker = SimpleNamespace(app_level=app_level)
        with mock.patch.object(appvolume, "set_level", set_level), \
                mock.patch.object(appvolume, "level", lambda exes, prefer="": at["now"]):
            self.do("volume", direction="set", level=10, app="Spotify")
            self.assertEqual((at["now"], mixer["now"]), (10, 1.0))
            self.assertEqual(self.undo(), "Spotify volume back to 70%.")
            self.assertEqual((at["now"], mixer["now"]), (70, 0.4))

    def test_up_never_jumps_the_mixer_to_full(self):
        """Review 2026-12-25: "turn Spotify up" went from 30% to 100% of what he hears."""
        at, mixer = {}, {}

        def set_level(exes, level=None, step=0.0, prefer=""):
            was = at["now"]
            at["now"] = max(0, min(100, round(100 * level if level is not None else was + 100 * step)))
            return was, at["now"]

        def app_level(exes, level=None, step=0.0):
            was = mixer["now"]
            mixer["now"] = round(max(0, min(1, was + step if level is None else level)), 3)
            return was, mixer["now"]
        self.tools.ducker = SimpleNamespace(app_level=app_level)
        with mock.patch.object(appvolume, "set_level", set_level), \
                mock.patch.object(appvolume, "level", lambda exes, prefer="": at["now"]):
            for start, args, end in (((50, 0.3), {}, (60, 0.3)), ((100, 0.3), {}, (100, 0.4)),
                                     ((100, 0.3), {"level": 5}, (100, 0.35)), ((100, 1.0), {}, (100, 1.0))):
                with self.subTest(start, **args):
                    at["now"], mixer["now"] = start
                    self.do("volume", direction="up", app="Spotify", **args)
                    self.assertEqual((at["now"], mixer["now"]), end)
                    self.undo()
                    self.assertEqual((at["now"], mixer["now"]), start)

    def test_sound_output(self):
        self.do("audio_output", device="Big speaker")
        self.assertEqual(self.out, {1: "B", 2: "B"})
        self.assertEqual(self.undo(), "Sound is back on Desk speakers.")
        self.assertEqual(self.out, {1: "A", 2: "C"})         # calls had their own

    def test_a_speaker_that_is_gone(self):
        self.do("audio_output", device="Big speaker")
        self.names = self.names[1:]
        self.assertEqual(self.undo(), "The speaker from before isn't connected any more, so I left the sound.")
        self.assertEqual(self.out[1], "B")

    def test_main_screen(self):
        w = self.screens()
        self.do("primary_monitor", screen="1")
        self.assertEqual(self.undo("change it back"), "Screen 2 is your main display again.")
        self.assertEqual((w.primary, w.calls), (2, ["D1", "D2"]))

    def move(self, tool="window", hwnd=3, to=3):
        def go(h, n):
            self.world.move(h, n, True)
        if tool == "window":
            with mock.patch.object(control, "find_window", return_value=hwnd), \
                    mock.patch.object(control, "move_to_monitor", go):
                return self.do("window", action="move", app="it", monitor=to)
        world = SimpleNamespace(move_to_screen=go)
        wc = SimpleNamespace(foreground=lambda: hwnd, pid_of=lambda h: 30, exe_of=lambda p: "audacity.exe",
                             windows=lambda: [], class_name=lambda h: "x", own_pid=lambda: 1)
        livestate.window_op("move", "", to, world=world, wc=wc)
        self.ran("window_ctl", {"op": "move", "monitor": to})

    def test_one_window(self):
        for tool in ("window", "window_ctl"):
            for hwnd in (3, 1):                               # 1 is maximised
                before = self.places()
                self.move(tool, hwnd)
                self.assertEqual(self.world.w(hwnd).screen, 3)
                self.assertEqual(self.undo("put it back"), "Put 1 window back.")
                self.assertEqual(self.places(), before)

    def test_one_window_blocked_by_a_show_can_be_asked_again(self):
        self.move()
        show = Win(9, "show.exe", "Show", 2, full=True)
        self.world.wins.append(show)
        self.assertIn("I changed nothing", self.undo())
        self.world.wins.remove(show)
        self.assertEqual(self.undo(), "Put 1 window back.")

    def test_everything_moved_takes_put_it_back_too(self):
        before = self.places()
        self.do("move_windows", which="all", screen="3")
        self.assertEqual(self.undo("put it back"), "Put 3 windows back.")
        self.assertEqual(self.places(), before)


class LeftAlone(Base):
    def test_he_changed_it_himself(self):
        self.do("volume", direction="set", level=80)
        self.level["A"] = 0.5
        self.assertEqual(self.undo(), "The volume changed since, so I left it alone.")
        self.assertEqual(self.level["A"], 0.5)
        self.do("volume", direction="set", level=60)          # another speaker, at the same level
        self.out[1] = "B"
        self.assertEqual(self.undo(), "The volume changed since, so I left it alone.")
        self.assertEqual(self.level["B"], 0.6)
        self.do("audio_output", device="Desk speakers")
        self.out[1] = "C"
        self.assertEqual(self.undo(), "The sound output changed since, so I left it alone.")
        self.assertEqual(self.out[1], "C")
        w = self.screens()
        self.do("primary_monitor", screen="1")
        w.primary = 3
        self.assertEqual(self.undo(), "The main display changed since, so I left it alone.")
        self.assertEqual(w.calls, ["D1"])

    def test_a_window_he_moved_resized_or_maximised(self):
        for change in ({"screen": 1}, {"off": (0, 0, 500, 500)}, {"zoomed": True}, {"mini": True}):
            Back.move(self)
            vars(self.world.w(3)).update(change)
            now = self.places()
            self.assertEqual(self.undo(), "Nothing was put back. audacity.exe changed since: left alone.", change)
            self.assertEqual(self.places(), now)
            vars(self.world.w(3)).update(screen=2, zoomed=False, mini=False)

    def test_nothing_changed_nothing_to_undo(self):
        w = self.screens()
        self.do("primary_monitor", screen="1")
        self.do("primary_monitor", screen="1")                # already: that is the last action
        self.assertIsNone(extras.match("undo that"))
        self.assertEqual(w.primary, 1)

    def test_only_the_last_action_and_not_for_long(self):
        w = self.screens()
        self.assertIsNotNone(w)
        for do, secs in ((lambda: self.do("volume", direction="set", level=80), 120),
                         (lambda: self.do("audio_output", device="Big speaker"), 120),
                         (lambda: self.do("primary_monitor", screen="1"), 600),
                         (lambda: Back.move(self), 600)):
            do()
            self.world.t += secs - 2
            self.assertEqual(extras.match("undo that"), BACK, secs)
            self.world.t += 3
            self.assertIsNone(extras.match("undo that"), secs)
        for tool, args in (("spotify_play", {}), ("window", {"action": "minimize"}), ("steps", {}),
                           ("whatsapp_open", {}), ("confirmed", {}), ("routine", {})):
            self.do("volume", direction="set", level=80)
            self.ran(tool, args)
            self.assertIsNone(extras.match("undo that"), tool)
            self.assertIsNone(extras.match("put it back"), tool)

    def test_minimise_or_screen_numbers_after_a_move(self):
        for action in ("minimize", "identify"):
            Back.move(self)
            self.ran("window", {"action": action})
            self.assertIsNone(extras.match("undo that"))

    def test_a_change_he_did_not_ask_for_just_now(self):
        self.do("volume", direction="set", level=80)
        self.world.t += 5
        self.tools.plan("volume", {"direction": "set", "level": 20}).run()      # a timer's or a routine's
        self.assertIsNone(extras.match("undo that"))

    def test_a_volume_that_failed(self):
        self.do("volume", direction="set", level=80)
        with mock.patch.object(tools, "system_volume", side_effect=OSError), \
                mock.patch.object(tools, "_tap"):
            self.do("volume", direction="set", level=30)
        self.assertIsNone(extras.match("undo that"))

    def test_control_mode_keeps_its_own(self):
        self.do("volume", direction="set", level=80)
        self.app.control = object()
        self.assertIsNone(extras.match("undo that"))

    def test_off(self):
        stage.stop()
        with mock.patch.object(tools, "default_outputs", side_effect=AssertionError("read")):
            self.do("volume", direction="set", level=80)
            self.tools.plan("audio_output", {"device": "Big speaker"}).run()
        self.assertIsNone(extras.match("undo that"))


class Talk(Base):
    def setUp(self):
        super().setUp()
        self.do("volume", direction="set", level=80)

    def test_words_that_are_not_an_undo(self):
        for text in ("you can't undo that kind of thing", "he took the book and put it back",
                     "I told him to put it back", "undo the clear", "put it back on the shelf", "cancel that",
                     "never mind", "turn it back on", "turn it back up", "bring it back to life",
                     "put them back", "put everything back", "undo my last message", "put it back to screen 2",
                     "don't undo that", "can you undo a commit in git", "go back", "stop that"):
            self.assertNotEqual(extras.match(text), BACK, text)

    def test_the_second_hearing(self):
        for alt, want in ((None, BACK), ("Undo it.", BACK), ("undo dat", BACK), ("Hindu temple", None),
                          ("How was the match yesterday?", None), ("turn it back on", None),
                          ("shift everything to the third monitor", None)):
            self.assertEqual(extras.match("undo that", alt), want, alt)

    def test_never_as_a_part_of_a_longer_sentence(self):
        app = SimpleNamespace(cfg={"commands": {"mode": "model"}}, _extras_on=lambda: True,
                              _habit_lane=lambda *a: None)
        with mock.patch.object(fastlane, "enabled", lambda: False):
            for part in ("put it back", "undo that"):
                self.assertIsNone(split._local(app, part, None, None, typed=False))
            self.do("move_windows", which="all", screen="3")
            self.assertIsNone(split._local(app, "put it back", None, None, typed=False))
            self.assertEqual(split._local(app, "undo that", None, None, typed=False), (BACK, "feature"))

    def test_learning_sees_that_he_undid_it(self):
        did = {"tool": "volume", "args": {"direction": "set", "level": 80}}
        undo = {"tool": BACK[0], "args": BACK[1]}
        self.assertEqual(confirm._undoes(did, undo, 5), "he said undo")
        self.assertIsNone(confirm._undoes(did, undo, 60))
        self.assertIsNone(confirm._undoes(did, {"tool": BACK[0], "args": {"which": "all"}}, 5))


class InTheApp(Base):
    def test_no_claude_call_and_not_after_an_unsure_wake(self):
        for meta, tool, level in (({}, "move_windows", 0.24), ({"unsure": True}, "ignore", 0.8)):
            a, mod = wired_app()
            a.extras_on, a._last_cmd, a.control = True, None, None
            stage.enable({}, hooks=SimpleNamespace(cancelled=lambda: False, app=a))
            self.level["A"] = 0.24
            self.tools.plan("volume", {"direction": "set", "level": 80}).run()
            a._last_cmd = {"tool": "volume", "args": {}, "at": self.world.t}
            entry = run(a, mod, "Undo that.", meta)
            a.brain.decide.assert_not_called()
            self.assertEqual((entry["tool"], self.level["A"]), (tool, level))


    def test_after_a_command_that_failed_or_was_stopped(self):
        """ "Undo that" is never about the volume from before it (review)."""
        from jarvis.app import Jarvis
        starts = Jarvis._undo_starts
        for name, args, left in (
                ("screen_task", {}, None), ("steps", {}, None), ("", None, None),
                ("move_windows", {"which": "all"}, None), ("move_windows", {"which": "back"}, BACK),
                ("answer", {}, BACK), ("ignore", {}, BACK)):
            self.do("volume", direction="set", level=80)
            starts(name, args)
            self.assertEqual(extras.match("undo that"), left, name)
        Back.move(self)
        self.do("move_windows", which="all", screen="1")
        starts("move_windows", {"which": "all"})
        self.assertEqual(extras.match("undo that"), BACK)

    def test_failed_and_stopped_in_the_app(self):
        for stop in (False, True):
            a, mod = wired_app()
            a.extras_on, a._last_cmd, a.control = True, None, None
            stage.enable({}, hooks=SimpleNamespace(cancelled=lambda: False, app=a))
            self.do("volume", direction="set", level=80)
            a._last_cmd = self.app._last_cmd
            if stop:
                a._stopped("open that", {})
            else:
                a._undo_starts("open_app", {"name": "x"})
            self.assertIsNone(extras.match("undo that"), stop)


    def steps_app(self, *steps):
        """The app, with these steps as Claude's answer and the real plans."""
        a, mod = wired_app()
        a.extras_on, a._last_cmd, a.control = True, None, None
        a.tools.plan = self.tools.plan
        a.brain.decide.return_value = ("steps", {"steps": [{"tool": t, "args": g} for t, g in steps]})
        stage.enable({}, hooks=SimpleNamespace(cancelled=a._cancel.is_set, app=a))
        return a, mod

    VOLUME = ("volume", {"direction": "set", "level": 80})

    def test_stopped_half_way_in_a_step_can_be_undone(self):
        """The box says "Say undo to put them back": also as one step of a command (2026-12-25)."""
        move = ("move_windows", {"which": "all", "screen": "3"})
        for steps in ([self.VOLUME, move], [move, self.VOLUME]):
            a, mod = self.steps_app(*steps)
            a._ran = lambda text, tool, args, *x, **k: self.ran(tool, args)
            self.app = a
            was, self.world.did = self.places(), []
            self.world.after = lambda: a._cancel.set() if len(self.world.did) == 1 else None
            run(a, mod, "Sort the sound and the windows.")
            self.assertNotEqual(self.places(), was)
            a._cancel.clear()
            self.world.after = lambda: None
            self.assertEqual(self.undo(), "Put 1 window back.")
            self.assertEqual(self.places(), was)

    def test_stopped_before_the_windows_leaves_older_moves(self):
        a, mod = self.steps_app(self.VOLUME, ("move_windows", {"which": "all", "screen": "1"}))
        self.do("move_windows", which="all", screen="3")
        a._last_cmd = self.app._last_cmd
        a.tools.plan = lambda n, g: tools.Plan("x", a._cancel.set)
        self.assertEqual(run(a, mod, "Sort the sound and the windows.")["outcome"], "stopped")
        self.assertIsNone(extras.match("undo that"))

    def test_put_back_as_one_step_of_a_command(self):
        """ "Volume 80 and put everything back" is about the windows from before it (2026-12-25)."""
        for steps in ([self.VOLUME, BACK], [BACK, self.VOLUME]):
            a, mod = self.steps_app(*steps)
            self.level["A"] = 0.24
            was = self.places()
            self.do("move_windows", which="all", screen="3")
            self.assertNotEqual(self.places(), was)
            entry = run(a, mod, "Sort the sound and the windows.")
            self.assertIn("Put 3 windows back.", entry["outcome"])
            self.assertEqual((self.places(), self.level["A"]), (was, 0.8))

    def test_put_back_planned_before_the_other_parts_run(self):
        """The same, cut into parts by jarvis.split: each part starts on its own."""
        from jarvis.app import Jarvis
        was = self.places()
        self.do("move_windows", which="all", screen="3")
        back = stage.plan(*BACK)
        Jarvis._undo_starts(*self.VOLUME)
        self.tools.plan(*self.VOLUME).run()
        Jarvis._undo_starts(*BACK)
        self.assertEqual(back.run(), "Put 3 windows back.")
        self.assertEqual((self.places(), self.level["A"]), (was, 0.8))

    def test_put_back_with_nothing_to_put_back_leaves_the_step_before(self):
        a, mod = self.steps_app(self.VOLUME, BACK)
        run(a, mod, "Sort the sound and the windows.")
        self.assertEqual(self.level["A"], 0.8)


class Slider(unittest.TestCase):
    def test_reads_the_slider(self):
        v = SimpleNamespace(Minimum=0.0, Maximum=2.0, Value=0.5)
        s = SimpleNamespace(GetRangeValuePattern=lambda: v)
        with mock.patch.object(appvolume, "find_slider", return_value=s):
            self.assertEqual(appvolume.level({"spotify.exe"}), 25)
        with mock.patch.object(appvolume, "find_slider", return_value=None):
            self.assertIsNone(appvolume.level({"spotify.exe"}))


if __name__ == "__main__":
    unittest.main()
