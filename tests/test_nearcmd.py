"""jarvis.nearcmd: a misheard command repaired by sound to a phrase he usually says, and
answers to a question with options. Made-up words only; no model, no files, no clock."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis import nearcmd  # noqa: E402

USED = [
    ("open second brain", "start_second_brain {}"),
    ("turn on second brain", "start_second_brain {}"),
    ("close second brain", "stop_second_brain {}"),
    ("shift claude to third monitor", "window claude 3"),
    ("shift brave to third monitor", "window brave 3"),
    ("shift brave to second monitor", "window brave 2"),
    ("open popcorn", "scene popcorn"),
    ("open brave", "open brave"),
    ("pause", "media pause"),
    ("play", "media play"),
    ("play netflix", "media play netflix"),
    ("volume up", "volume up"),
    ("volume down", "volume down"),
    ("make screen two the primary monitor", "primary 2"),
    ("make screen one the primary monitor", "primary 1"),
]


def store(extra=()):
    st = nearcmd.Store()
    for say, act in list(USED) + list(extra):
        st.add(say, act)
        st.add(say, act)
    return st


def fix(a, b=None, st=None):
    got, why = nearcmd.repair_with(st or store(), a, b)
    return got.say if got else None


class RepairTest(unittest.TestCase):
    def test_mishearings_of_what_he_says(self):
        cases = [
            ("Open Second Brain.", "Open second rain.", "open second brain"),
            ("Turn on second brain.", "Turn on second ring.", "turn on second brain"),
            ("Shift my cloud to third monitor.", "Shift my clot to third monitor.",
             "shift claude to third monitor"),
            ("Open Brave.", "Open brace.", "open brave"),
            ("Poppin' popcorn.", "Opened popc", "open popcorn"),
            ("Play Net", "Play Netflix.", "play netflix"),
            ("Shift brace to second monitor", "Shift brave to second monitor.",
             "shift brave to second monitor"),
            ("New second brain.", "Close second rain", "close second brain"),
            ("Volume up", "Volume app", "volume up"),
        ]
        for a, b, want in cases:
            self.assertEqual(fix(a, b), want, (a, b))

    def test_a_number_heard_as_a_sound_alike(self):
        # "to" stands where the known phrase has "two", in both hearings.
        self.assertEqual(fix("Make screen to the primary monitor.",
                             "Make screen to the primary monitor"),
                         "make screen two the primary monitor")

    def test_one_word_commands_need_one_exact_hearing(self):
        self.assertEqual(fix("Pause.", "Boss"), "pause")
        self.assertIsNone(fix("Boss", "Bus"))
        self.assertIsNone(fix("Late.", None))
        self.assertIsNone(fix("Play.", "Later."))
        # More words than the command has: not that command.
        self.assertIsNone(fix("Play Velmora", "Play"))

    def test_words_that_decide_the_meaning_are_never_guessed(self):
        cases = [
            ("Shift Brave to first monitor", "Shift brave to first monitor"),   # another screen
            ("Volume cup", "Volume town"),                # neither hearing has up or down
            ("First Second Brain.", "Pause second drain."),   # no verb heard, a wrong one
            ("Don't open brave", "Don't open brace"),     # a "don't" the phrase lacks
            ("Play Netflix on the third monitor.", "Play Netflix on the third monitor."),
            ("Make screen to the primary monitor.", "Next screen three the primary monitor"),
        ]
        for a, b in cases:
            self.assertIsNone(fix(a, b), (a, b))

    def test_talk_and_false_wakes_repair_nothing(self):
        for a, b in [("Yeah.", "Bye."), ("See you next time!", "Netflix."), ("Buzz!", "Boys"),
                     ("Make", None), ("It's also fun.", None), ("open brief.", "Open race."),
                     ("I know, I know, you want him back.", "I know you want him back"),
                     ("Next song.", "Until next time.")]:
            self.assertIsNone(fix(a, b), (a, b))

    def test_one_hearing_alone_must_be_nearly_exact(self):
        self.assertIsNone(fix("Open second rain."))
        self.assertIsNone(fix("Shift my clot to third monitor."))

    def test_two_phrases_that_fit_and_mean_different_things(self):
        st = store([("open brain", "something else")])
        got, why = nearcmd.repair_with(st, "Open brane.", "Open brave.")
        # "open brave" (exact in one hearing) and "open brain" both fit: no repair.
        self.assertIsNone(got)
        self.assertEqual(why, "two things he says fit")

    def test_already_what_he_says_is_left_to_the_lanes(self):
        got, why = nearcmd.repair_with(store(), "Open Brave.", "Open brave")
        self.assertIsNone(got)
        self.assertEqual(why, "already what he says")

    def test_safety_tier_words_never(self):
        st = store([("delete this file", "x"), ("buy it now", "y")])
        self.assertIsNone(fix("Delete this vile", "Delete this file", st))
        self.assertIsNone(fix("Bye it now", "Buy it now", st))


class StoreTest(unittest.TestCase):
    def test_a_phrase_needs_two_uses(self):
        st = nearcmd.Store()
        st.add("open second brain", "a")
        self.assertEqual(len(st), 0)
        st.add("Open Second Brain.", "a")
        self.assertEqual(len(st), 1)

    def test_one_use_counts_when_its_action_is_a_frequent_one_and_the_words_ask(self):
        st = nearcmd.Store()
        for say in ("open spotify", "launch spotify", "start spotify"):
            st.add(say, "open_app spotify", "open_app", {"name": "Spotify"})
        self.assertEqual(len(st), 3)          # three wordings, one action asked 3 times
        # Words that don't ask for it ("Yeah." that once opened it by accident) never.
        st.add("yeah", "open_app spotify", "open_app", {"name": "Spotify"})
        self.assertNotIn(("yeah",), st.known)

    def test_a_wrong_use_drops_the_phrase(self):
        st = store()
        self.assertIn(tuple(nearcmd.tokens("open brave")), st.known)
        st.drop("Open Brave.")
        self.assertNotIn(tuple(nearcmd.tokens("open brave")), st.known)

    def test_words_with_two_different_actions_are_not_known(self):
        st = nearcmd.Store()
        for act in ("a", "b", "a", "b"):
            st.add("play it", act)
        self.assertEqual(len(st), 0)

    def test_build_from_log_rows(self):
        def row(i, heard, tool, args, outcome="done", **kw):
            r = {"t": "2026-11-21 10:%02d:00" % i, "heard": heard, "tool": tool,
                 "args": args, "source": "model", "outcome": outcome,
                 "wake": {"stock": 0.5, "personal": 0.9, "voice": 0.6}}
            r.update(kw)
            return r
        rows = [row(1, "Open second brain.", "start_second_brain", {}),
                row(5, "Open second brain.", "start_second_brain", {}),
                row(9, "Type hello there", "type_text", {"text": "hello there"}),
                row(12, "Type hello there", "type_text", {"text": "hello there"}),
                row(15, "Shut down.", "jarvis_shutdown", {}),
                row(18, "Shut down.", "jarvis_shutdown", {}),
                row(21, "Play Netflix.", "media", {"action": "play"}, outcome="ignored"),
                row(24, "(Hey Jarvis while a video or song was playing)", "media", {},
                    source="wake")]
        import datetime
        now = datetime.datetime(2026, 11, 22).timestamp()
        st = nearcmd.build(rows, now=now)
        self.assertEqual([k.say for k in st.known.values()], ["open second brain"])


class OptionTest(unittest.TestCase):
    Q = "Which speaker: Desk Input, Sound Slick, WH-1000XM4 headphones, Speakers?"

    def test_the_options_of_a_question(self):
        self.assertEqual(nearcmd.options_in(self.Q),
                         ["Desk Input", "Sound Slick", "WH-1000XM4 headphones",
                          "Speakers"])
        self.assertEqual(nearcmd.options_in("Which one: Paper Lanterns, or Hide and Seek?"),
                         ["Paper Lanterns", "Hide and Seek"])
        self.assertEqual(nearcmd.options_in("Which show?"), [])
        self.assertEqual(nearcmd.options_in("Type \"hello\"?"), [])

    def test_by_sound(self):
        o = nearcmd.options_in(self.Q)
        self.assertEqual(nearcmd.pick_option("Sound sleep", "sound slick", o)[0], "Sound Slick")
        self.assertEqual(nearcmd.pick_option("the headphones", "The headphones.", o)[0],
                         "WH-1000XM4 headphones")
        self.assertEqual(nearcmd.pick_option("speakers", None, o)[0], "Speakers")

    def test_counted(self):
        o = nearcmd.options_in(self.Q)
        self.assertEqual(nearcmd.pick_option("the second one", "the second one", o)[0],
                         "Sound Slick")
        self.assertEqual(nearcmd.pick_option("Number three.", None, o)[0],
                         "WH-1000XM4 headphones")
        self.assertEqual(nearcmd.pick_option("the last one", None, o)[0], "Speakers")
        self.assertIsNone(nearcmd.pick_option("the ninth one", None, o)[0])

    def test_not_an_option(self):
        o = nearcmd.options_in(self.Q)
        for a, b in [("Yes", "Yes."), ("I don't know", None), ("never mind", "never mind"),
                     ("play Netflix", "play Netflix")]:
            self.assertIsNone(nearcmd.pick_option(a, b, o)[0], (a, b))

    def test_the_hearings_name_different_options(self):
        o = nearcmd.options_in(self.Q)
        self.assertIsNone(nearcmd.pick_option("Sound Slick", "Speakers", o)[0])


class LiveLaneTest(unittest.TestCase):
    def tearDown(self):
        nearcmd.disable()

    def rows(self):
        return [{"t": "2026-11-21 10:%02d:00" % i, "heard": "Open second brain.",
                 "tool": "start_second_brain", "args": {}, "source": "model",
                 "outcome": "done", "wake": {"stock": 0.5, "personal": 0.9, "voice": 0.6}}
                for i in (1, 5, 9)]

    def test_off_by_default(self):
        self.assertFalse(nearcmd.DEFAULTS["enabled"])
        nearcmd.enable({}, rows=self.rows())
        self.assertFalse(nearcmd.enabled())
        self.assertIsNone(nearcmd.repair("Open second rain.", "Open Second Brain."))
        self.assertEqual(nearcmd.LAST["why"], "off")
        self.assertIsNone(nearcmd.answer("the second one", None, "Which one: A, or B?"))

    def test_on(self):
        nearcmd.enable({"enabled": True}, rows=self.rows())
        self.assertEqual(nearcmd.repair("Open second rain.", "Open Second Brain."),
                         "open second brain")
        self.assertEqual(nearcmd.LAST["hit"], "open second brain")
        self.assertEqual(nearcmd.answer("the second one", None, "Which one: Alpha, or Beta?"),
                         "Beta")

    def test_shadow_only_reports(self):
        nearcmd.enable({"shadow": True}, rows=self.rows())
        self.assertFalse(nearcmd.enabled())
        self.assertIsNone(nearcmd.repair("Open second rain.", "Open Second Brain."))
        self.assertEqual(nearcmd.LAST["hit"], "open second brain")
        self.assertTrue(nearcmd.LAST["shadow"])


class BackgroundBuildTest(unittest.TestCase):
    """2026-12-04: the table is built on its own thread from the log file, so a command
    never waits ~1 s for it; until it is ready the lane just repairs nothing."""

    def tearDown(self):
        nearcmd.disable()

    def test_built_off_the_command_path(self):
        import json
        import tempfile
        import threading
        from pathlib import Path
        from unittest import mock
        rows = LiveLaneTest.rows(None)
        gate = threading.Event()
        real_build = nearcmd.build

        def slow_build(r, cfg):
            gate.wait(5)
            return real_build(r, cfg)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("jarvis.config.DATA_DIR", Path(d)), \
                mock.patch.object(nearcmd, "build", side_effect=slow_build):
            (Path(d) / "command_log.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            nearcmd.enable({"enabled": True})
            # Not built yet: the command goes on at once, nothing repaired.
            self.assertIsNone(nearcmd.repair("Open second rain.", "Open Second Brain."))
            self.assertEqual(nearcmd.LAST["why"], "nothing known yet")
            gate.set()
            nearcmd._BUILDING.join(5)
            self.assertEqual(nearcmd.repair("Open second rain.", "Open Second Brain."),
                             "open second brain")


if __name__ == "__main__":
    unittest.main()
