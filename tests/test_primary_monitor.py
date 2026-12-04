"""Rule 85 (design note): "make my second monitor my main monitor". The phrases, the
plan and the Windows change with fakes only: no real screen is ever switched."""
from __future__ import annotations

import unittest

from jarvis import agent, commands, displays, extras, pccontrol


def got(text, alt=None):
    r = pccontrol.match(text, alt)
    return (r[0], r[1]["screen"]) if r and r[0] == "primary_monitor" else None


class PhraseTest(unittest.TestCase):
    def test_numbers(self):
        for text, screen in [
                ("Jarvis, make my second monitor my main monitor.", "2"),
                ("make my first monitor the primary monitor", "1"),
                ("make the third one my main monitor", "3"),
                ("change my primary monitor to my first one", "1"),
                ("change my main display to screen 3", "3"),
                ("set screen 2 as primary", "2"),
                ("set my primary monitor to the third one", "3"),
                ("switch my primary screen to the second one", "2"),
                ("switch primary monitor to 3", "3"),
                ("make my primary monitor the second one", "2"),
                ("can you make monitor 2 my primary display please", "2"),
                ("I want my first monitor to be my main monitor", "1"),
                ("doosre monitor ko main bana do", "2"),
                ("pehle monitor ko main monitor bana do", "1"),
                ("screen 2 ko primary banao", "2")]:
            self.assertEqual(got(text), ("primary_monitor", screen), text)

    def test_by_place_or_this_screen(self):
        for text, screen in [("make the middle monitor primary", "middle"),
                             ("make the left monitor my main one", "left"),
                             ("make the projector my main screen", "projector"),
                             ("make this my main monitor", "front"),
                             ("make this screen primary", "front")]:
            self.assertEqual(got(text), ("primary_monitor", screen), text)

    def test_other_requests_are_left_alone(self):
        for text in ["move this to my main monitor", "move Brave to my main monitor",
                     "make my main monitor brighter", "open Netflix on my main monitor",
                     "dim the main screen", "switch my main monitor to HDMI",
                     "set my main monitor to 70 percent", "make 2 the default",
                     "set the second one as default", "make my screen the main one",
                     "make the screen primary", "set all screens as primary",
                     "make my main monitor my main monitor",
                     "make my second monitor my main speaker", "what is my main monitor",
                     "put this on my second monitor", "make it full screen"]:
            self.assertIsNone(got(text), text)

    def test_second_hearing(self):
        text = "make my second monitor my main monitor"
        self.assertIsNotNone(got(text, "make my second monitor my main monitor"))
        self.assertIsNotNone(got(text, "make my second mana tar my man"))   # unclear: kept
        self.assertIsNone(got(text, "make my third monitor my main monitor"))
        self.assertIsNone(got(text, "dim the middle screen"))

    def test_reaches_pc_control_first_and_is_not_refused_from_the_phone(self):
        pccontrol.enable()
        self.addCleanup(pccontrol.disable)
        text = "make my second monitor my main monitor"
        for mod in extras.MODULES:
            mod = mod if not isinstance(mod, str) else getattr(__import__("jarvis." + mod), mod)
            if getattr(mod, "match", None) and mod.match(text):
                break
        self.assertIs(mod, pccontrol)
        self.assertIsNone(commands.match(text))
        self.assertFalse(agent.remote_refusal(text))
        self.assertEqual(pccontrol.asks(text), ("primary_monitor", {"screen": "2"}))


class Screens:
    """His three screens, made up: 1 = right, 2 = middle (primary), 3 = left projector."""

    def __init__(self, result="done", takes=True):
        self.primary, self.result, self.takes, self.calls = 2, result, takes, []

    def monitors(self):
        names = {1: "right", 2: "middle", 3: "left, projector"}
        return [{"number": n, "name": names[n], "primary": n == self.primary,
                 "device": f"D{n}"} for n in (1, 2, 3)]

    def set_primary(self, device):
        self.calls.append(device)
        if self.takes and self.result == "done":
            self.primary = int(device[1:])
        return self.result


class PlanTest(unittest.TestCase):
    def run_plan(self, screen, world, front=1):
        pccontrol.enable(monitors=world.monitors, set_primary=world.set_primary,
                         front_hwnd=lambda: 5, monitor_of=lambda h, mons: front,
                         sleep=lambda s: None)
        self.addCleanup(pccontrol.disable)
        return pccontrol.plan("primary_monitor", {"screen": screen}).run()

    def test_switches_and_checks(self):
        w = Screens()
        self.assertEqual(self.run_plan("1", w), "Screen 1 is now your main display.")
        self.assertEqual(w.calls, ["D1"])

    def test_by_place_and_this_screen(self):
        w = Screens()
        self.assertEqual(self.run_plan("projector", w), "Screen 3 is now your main display.")
        w = Screens()
        self.assertEqual(self.run_plan("front", w, front=3),
                         "Screen 3 is now your main display.")

    def test_already_main_changes_nothing(self):
        w = Screens()
        self.assertEqual(self.run_plan("2", w), "Screen 2 is already your main display.")
        self.assertEqual(w.calls, [])

    def test_a_screen_that_is_not_there(self):
        w = Screens()
        self.assertEqual(self.run_plan("4", w), "You have 3 screens: say 1 to 3.")
        self.assertEqual(w.calls, [])

    def test_windows_says_no_or_nothing_moves(self):
        for w in (Screens(result="failed 87"), Screens(takes=False)):
            self.assertEqual(self.run_plan("1", w),
                             "Windows didn't make screen 1 your main display.")


class FakeApi:
    """Three active screens as Windows reports them (his layout, 2026-11-28)."""

    def __init__(self, error=0):
        self.paths = (displays._Path * 3)()
        self.modes = (displays._Mode * 4)()
        for i, (x, y) in enumerate([(-1920, 0), (1920, 6), (0, 0)]):
            self.paths[i].source.id = i
            m = self.modes[i]
            m.type, m.id = displays.MODE_SOURCE, i
            m.u.source.width, m.u.source.height = 1920, 1080
            m.u.source.x, m.u.source.y = x, y
        self.modes[3].type, self.modes[3].id = 2, 0          # a target mode: untouched
        self.modes[3].u.raw[0] = 123456789
        self.error, self.applied = error, []

    def query(self):
        return self.paths, self.modes

    def source_name(self, adapter, source_id):
        return fr"\\.\DISPLAY{source_id + 1}"

    def apply(self, paths, modes, flags):
        places = [(modes[i].u.source.x, modes[i].u.source.y) for i in range(3)]
        self.applied.append((places, flags))
        return self.error


class WindowsChangeTest(unittest.TestCase):
    def test_every_screen_moves_by_the_same_amount(self):
        api = FakeApi()
        self.assertEqual(displays.set_primary(r"\\.\DISPLAY2", api=api), "done")
        (places, flags), = api.applied
        self.assertEqual(places, [(-3840, -6), (0, 0), (-1920, -6)])
        self.assertTrue(flags & displays.SDC_APPLY and flags & displays.SDC_SAVE_TO_DATABASE)
        self.assertFalse(flags & displays.SDC_VALIDATE)
        self.assertEqual(api.modes[3].u.raw[0], 123456789)

    def test_validate_never_applies(self):
        api = FakeApi()
        displays.set_primary(r"\\.\DISPLAY1", validate=True, api=api)
        flags = api.applied[0][1]
        self.assertTrue(flags & displays.SDC_VALIDATE)
        self.assertFalse(flags & (displays.SDC_APPLY | displays.SDC_SAVE_TO_DATABASE))

    def test_already_missing_and_failed(self):
        api = FakeApi()
        self.assertEqual(displays.set_primary(r"\\.\DISPLAY3", api=api), "already")
        self.assertEqual(displays.set_primary(r"\\.\DISPLAY9", api=api), "missing")
        self.assertEqual(api.applied, [])
        self.assertEqual(displays.set_primary(r"\\.\DISPLAY1", api=FakeApi(error=87)),
                         "failed 87")

    def test_structure_sizes_match_windows(self):
        import ctypes
        sizes = [ctypes.sizeof(c) for c in (displays._SourceInfo, displays._TargetInfo,
                                            displays._Path, displays._Mode,
                                            displays._SourceName)]
        self.assertEqual(sizes, [20, 48, 72, 64, 84])


if __name__ == "__main__":
    unittest.main()
