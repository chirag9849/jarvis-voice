"""jarvis.followup (answers read with their request) and its wiring in app.py, plus
scripts/eval_followups.py's classifier. Made-up words and fakes only: no model, no
windows, media or volume."""
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from jarvis import followup  # noqa: E402
from jarvis import config as jcfg  # noqa: E402

VOL_Q = "What volume should I set Spotify to?"
SPEAKER_Q = ("Which speaker: Desk Input, Blue IV headphones, WH-1000XM4 headphones, "
             "or Room speakers?")
TOTAL_Q = ("Do you want me to total what you spent over the last two days? I don't "
           "have a per-day figure.")


class Merge(unittest.TestCase):
    def test_slot_finishes_a_cut_off_request(self):
        got = followup.merge("Set Spotify audio to-", VOL_Q, "40%.")
        self.assertEqual(got["text"], "Set Spotify audio to 40%")
        self.assertEqual(got["kind"], "slot")
        got = followup.merge("Switch my default emailing to...",
                             "Which app should be your default for email?", "Outlook.")
        self.assertEqual(got["text"], "Switch my default emailing to Outlook")

    def test_slot_needs_a_cut_off_request(self):
        self.assertIsNone(followup.merge("Open Netflix on the third monitor",
                                         "What should I put on Netflix?", "Dark."))

    def test_slot_hearings_must_agree(self):
        self.assertIsNotNone(followup.merge("Set Spotify audio to-", VOL_Q, "40%",
                                            "40 percent"))
        self.assertIsNone(followup.merge("Set Spotify audio to-", VOL_Q, "40%", "14%"))

    def test_yes_to_a_proposal(self):
        got = followup.merge("How much did it cost me?", TOTAL_Q, "Yes.", "Yeah.")
        self.assertEqual(got["text"], "total what I spent over the last two days")
        self.assertEqual(got["kind"], "yes")

    def test_no_or_unclear_to_a_proposal(self):
        for reply in ("No.", "Yes, no wait.", "Not now.", "Yes please do it right now ok"):
            self.assertIsNone(followup.merge("How much?", TOTAL_Q, reply), reply)
        self.assertIsNone(followup.merge("How much?", TOTAL_Q, "Yes.", "No."))

    def test_a_choice_question_is_no_proposal(self):
        self.assertIsNone(followup.proposal(
            "Do you want me to play the latest one, or something specific?"))

    def test_option_pick(self):
        got = followup.merge("Change my speakers to my headphones", SPEAKER_Q,
                             "WHXM 1004")
        self.assertEqual(got["text"], "Change my speakers to WH-1000XM4 headphones")
        self.assertEqual(got["kind"], "option")

    def test_option_unclear_or_echo(self):
        self.assertIsNone(followup.merge("Change my speakers", SPEAKER_Q, "the blue"
                                         " one or the room"))
        # Jarvis echoing its own mishearings is no list of choices.
        self.assertEqual(followup.options('Which show did you mean? I heard "Blue Harbor"'
                                          ' or "Blue harbour".'), [])

    def test_kinds_filter(self):
        self.assertIsNone(followup.merge("Change my speakers to my headphones",
                                         SPEAKER_Q, "WHXM 1004", kinds=followup.EARLY))
        self.assertIsNone(followup.merge("Set Spotify audio to-", VOL_Q, "40%",
                                         kinds=followup.LATE))

    # ---- three ways it could go wrong in real use -----------------------------------

    def test_break_1_a_new_command_in_the_answer_window(self):
        # He gives up on the question and asks for something else.
        for reply in ("Play Spotify.", "Open Brave", "Pause.", "What time is it?"):
            self.assertIsNone(followup.merge("Set Spotify audio to-", VOL_Q, reply), reply)

    def test_break_2_talk_or_a_tv_line_in_the_answer_window(self):
        # Words not meant for Jarvis must never finish a cut-off request (a design rule).
        for reply in ("That's what she said.", "I know, right?", "he was there",
                      "we are going to the mall today"):
            self.assertIsNone(followup.merge("Set Spotify audio to-", VOL_Q, reply), reply)
            self.assertIsNone(followup.merge("Change my speakers", SPEAKER_Q, reply), reply)

    def test_break_3_a_misheard_value(self):
        # The two hearings disagree: no guess; the old path (Claude with the question).
        self.assertIsNone(followup.merge("Switch my default emailing to...",
                                         "Which app should be your default for email?",
                                         "Outro.", "Outlook."))


def _jarvis(on: bool):
    from jarvis import app as japp
    j = japp.Jarvis.__new__(japp.Jarvis)
    cfg = jcfg._merge(jcfg.DEFAULTS, {})
    cfg["followup"] = {"enabled": on}
    cfg["split"]["enabled"] = False
    j.cfg = cfg
    j.dry_run = True
    j.memory = mock.MagicMock()
    j.tools = mock.MagicMock()
    j.overlay = mock.MagicMock()
    j.brain = mock.MagicMock()
    j.listener = j.whisper = j.ducker = j._duck = j.lane = None
    j._busy = threading.Lock()
    j._stopping = False
    j.credit_check = False
    j._pending = None
    j.extras_on = False
    j._held_box = False
    j.follow_up = None
    j._cancel = threading.Event()
    j._ctx = None
    j._last_cmd = None
    return j


class Done(Exception):
    pass


def _run(j, text, pending, answers):
    """Drive _decide_and_act; `answers` maps the words Claude is asked with to its
    decision. Returns (calls to the brain, final decision or outcome, entry)."""
    calls = []

    def brain(t, meta, pend, context, entry, t0):
        calls.append((t, bool(pend)))
        return answers.get(t, ("ignore", {}))

    def feed(t, name, args, m):
        if name == "ignore":
            return False
        raise Done((name, args))

    entry = {"heard": text}
    with mock.patch.object(j, "_ask_brain", brain), \
            mock.patch.object(j, "_feed_second_brain", feed), \
            mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
            mock.patch.object(j, "_flash", lambda *a, **k: None), \
            mock.patch.object(j, "_ask_back", lambda *a, **k: None), \
            mock.patch.object(j, "_run_plan", lambda *a, **k: None), \
            mock.patch.object(j, "_ask_confirm", lambda *a, **k: None), \
            mock.patch("time.sleep", lambda s: None):
        try:
            j._decide_and_act(text, 0.0, pending, entry, {"alt": None, "strong": True})
            got = entry.get("outcome")
        except Done as d:
            got = d.args[0]
    return calls, got, entry


def _pending(request, question):
    import time
    return {"request": request, "question": question, "rounds": 1,
            "at": time.monotonic()}


class Wiring(unittest.TestCase):
    def test_off_changes_nothing(self):
        j = _jarvis(False)
        calls, got, entry = _run(j, "40%.", _pending("Set Spotify audio to-", VOL_Q), {})
        self.assertEqual(calls, [("40%.", True)])        # Claude, with the question
        self.assertEqual(got, "ignored (question kept)")
        self.assertNotIn("followup", entry)
        # On by default since 2026-12-04 (owner); off with [followup] enabled = false.
        self.assertEqual(jcfg.DEFAULTS["followup"]["enabled"], True)
        self.assertEqual(jcfg.DEFAULTS["followup"]["ai_pick"], True)

    def test_on_slot_is_a_fresh_request(self):
        j = _jarvis(True)
        want = ("volume", {"app": "spotify", "level": 40})
        calls, got, entry = _run(j, "40%.", _pending("Set Spotify audio to-", VOL_Q),
                                 {"Set Spotify audio to 40%": want})
        self.assertEqual(calls, [("Set Spotify audio to 40%", False)])
        self.assertEqual(got, want)
        self.assertEqual(entry["followup"]["kind"], "slot")

    def test_on_option_only_after_claude_ignored(self):
        j = _jarvis(True)
        want = ("audio_output", {"device": "WH-1000XM4 headphones"})
        calls, got, entry = _run(j, "WHXM 1004",
                                 _pending("Change my speakers to my headphones", SPEAKER_Q),
                                 {"Change my speakers to WH-1000XM4 headphones": want})
        self.assertEqual(calls, [("WHXM 1004", True),
                                 ("Change my speakers to WH-1000XM4 headphones", False)])
        self.assertEqual(got, want)
        self.assertEqual(entry["followup"]["model_said"], "ignore")

    def test_on_option_claude_right_first_time_unchanged(self):
        j = _jarvis(True)
        want = ("audio_output", {"device": "WH-1000XM4 headphones"})
        calls, got, _ = _run(j, "WHXM 1004",
                             _pending("Change my speakers to my headphones", SPEAKER_Q),
                             {"WHXM 1004": want})
        self.assertEqual(calls, [("WHXM 1004", True)])
        self.assertEqual(got, want)

    def test_on_no_question_no_change(self):
        j = _jarvis(True)
        calls, got, entry = _run(j, "Outlook.", None, {})
        self.assertEqual(calls, [("Outlook.", False)])
        self.assertNotIn("followup", entry)

    def test_on_merged_words_meet_the_safety_rules(self):
        # A yes to a proposal is decided as that request with every check: the stop
        # word and the fixed safety rules see the merged words too.
        j = _jarvis(True)
        with mock.patch("jarvis.commands.match",
                        side_effect=lambda t, mode: ("jarvis_shutdown", {})
                        if t == "shut down Jarvis" else None):
            calls, got, _ = _run(j, "Yes.", _pending("I'm done", "Should I shut down "
                                                     "Jarvis?"), {})
        self.assertEqual(calls, [])
        self.assertEqual(got, ("jarvis_shutdown", {}))


class Classifier(unittest.TestCase):
    def test_classes(self):
        import eval_followups as ev
        rows = [
            {"t": "2026-01-01 10:00:00", "heard": "Set Spotify audio to-", "tool": "ask",
             "outcome": "asked: What volume should I set Spotify to?"},
            {"t": "2026-01-01 10:00:05", "heard": "40%.", "tool": "ignore",
             "answering": VOL_Q, "outcome": "ignored"},
            {"t": "2026-01-01 10:05:00", "heard": "Play Dark on Netflix", "tool": "x",
             "outcome": "done"},
            {"t": "2026-01-01 10:05:20", "heard": "pause it", "tool": "media",
             "outcome": "done"},
            {"t": "2026-01-01 10:10:00", "heard": "open Spotify and play my liked songs",
             "tool": "spotify_play", "outcome": "done"},
            {"t": "2026-01-01 10:10:20", "heard": "open Spotify and play my liked songs",
             "tool": "steps", "outcome": "done"},
            {"t": "2026-01-01 10:20:00", "heard": "(no answer)", "tool": None},
        ]
        recs = {r["i"]: r for r in ev.classify(rows)}
        self.assertEqual(recs[1]["cls"], "answer")
        self.assertEqual((recs[1]["result"], recs[1]["reason"]), ("fail", "answer_unused"))
        self.assertEqual(recs[3]["cls"], "followup")
        self.assertEqual(recs[4]["cls"], "multi")
        self.assertEqual((recs[4]["result"], recs[4]["reason"]), ("fail", "retried"))
        self.assertEqual(recs[5]["cls"], "retry")
        self.assertNotIn(6, recs)
        self.assertIn("answer", ev.table(list(recs.values())))


if __name__ == "__main__":
    unittest.main()
