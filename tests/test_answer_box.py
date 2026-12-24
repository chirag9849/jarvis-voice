"""Control mode's written answers and questions in the box (2026-12-22). Layout maths and
the overlay loop with fakes: nothing is shown on a real screen."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import island, overlay

W, H = 1920, 1040
THEMES = ("glass", "sui")
PARA = ("This page is an order summary from a shoe shop. You are buying one pair of running "
        "shoes for ₹3,499, and nothing has been charged yet.")
LONG = "\n\n".join(f"{i} " + PARA for i in range(12))
URL = "https://example.in/help/returns?region=india&session=" + "a1b2" * 80


def make(s=1.0, theme="glass"):
    return island.Island(s, max_w=W - 34, theme=theme, screen_w=W, screen_h=H)


def state(text, **extra):
    return island.State("answer", "Jarvis", extra=dict(text=text, **extra))


def all_text(isl, st):
    first = isl.layout(st)
    return " ".join(" ".join(isl.layout(st, p).lines) for p in range(first.pages))


def squash(text):
    return "".join(text.split())


class ParseTest(unittest.TestCase):
    def test_paragraphs_lists_and_bold(self):
        blocks = island.parse_answer("## Title\nSome **bold words**.\n\n1. one\n2) two\n- three")
        self.assertEqual([(k, m) for k, m, _ in blocks],
                         [("para", ""), ("para", ""), ("num", "1."), ("num", "2."),
                          ("bullet", "•")])
        self.assertEqual(blocks[1][2][1], [("bold", True)])
        self.assertEqual(blocks[1][2][2], [("words", True), (".", False)])

    def test_half_arrived_markup_shows_no_stars(self):
        for t in ("The **Place or", "The **Place order*", "The **"):
            words = [p for _, _, ws in island.parse_answer(t) for w in ws for p, _ in w]
            self.assertNotIn("*", "".join(words), t)

    def test_a_year_is_not_a_list(self):
        self.assertEqual(island.parse_answer("2024. was a good year")[0][0], "para")


class LayoutTest(unittest.TestCase):
    def test_comfortable_width_and_line_length(self):
        for theme in THEMES:
            for s in (1.0, 1.25, 1.5):
                lay = make(s, theme).layout(state(PARA * 3))
                longest = max(len(x) for x in lay.lines)
                self.assertTrue(55 <= longest <= 82, (theme, s, longest))
                self.assertGreater(lay.line_h, lay.f_text.size * 1.4)

    def test_long_answers_are_paged_within_40_percent_and_never_cut(self):
        for theme in THEMES:
            for s in (1.0, 1.5):
                isl = make(s, theme)
                st = state(LONG + "\n" + URL)
                first = isl.layout(st)
                self.assertGreater(first.pages, 1)
                for p in range(first.pages):
                    lay = isl.layout(st, p)
                    self.assertEqual((lay.w, lay.h), (first.w, first.h))
                    self.assertLessEqual(lay.h, round(0.4 * H))
                    self.assertIn(f"{p + 1} of {first.pages}", [o[2] for o in lay.ops])
                self.assertEqual(squash(all_text(isl, st)), squash(LONG + URL))

    def test_every_run_stays_inside_the_box(self):
        for theme in THEMES:
            st = state(URL + " " + "x" * 700, note=URL, chip="Listening")
            lay = make(1.25, theme).layout(st)
            for x, y, text, f, _role in lay.ops:
                self.assertLessEqual(x + f.getlength(text), lay.w, text)
                self.assertLessEqual(y + f.size, lay.h, text)

    def test_a_note_does_not_move_text_to_other_pages(self):
        isl = make()
        a, b = isl.layout(state(LONG)), isl.layout(state(LONG, note="Say Hey Jarvis first"))
        self.assertEqual((a.pages, a.lines), (b.pages, b.lines))
        self.assertGreater(b.h, a.h)

    def test_question_choices_are_numbered_lines(self):
        st = island.State("answer", "Jarvis asks", extra=dict(
            text="Which one?", choices=("Paint", "Calculator"), question=True))
        lay = make().layout(st)
        self.assertEqual(lay.lines, ["Which one?", "Paint", "Calculator"])
        self.assertEqual([o[2] for o in lay.ops if o[4] == "accent"], ["1.", "2."])

    def test_frames_draw_in_both_themes(self):
        for theme in THEMES:
            isl = make(1.25, theme)
            st = state("नमस्ते ₹ → " + LONG, chip="Working", note="hint")
            lay = isl.layout(st)
            img = isl.frame(st, lay.w, lay.h, 1.0, lay=lay)
            self.assertEqual(img.size, (lay.w + 2 * isl.pad, lay.h + 2 * isl.pad))
            isl.frame(st, lay.w // 2, 40, 1.0, lay=lay)          # still springing open

    def test_hindi_short_i_without_the_shaper(self):
        with mock.patch.object(island, "_shapes_hindi", return_value=False):
            self.assertEqual(island._visual("कि"), "िक")
            self.assertEqual(island._visual("स्थिति"), "\u093f\u0938\u094d\u0925\u093f\u0924")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t


class _Box(unittest.TestCase):
    def setUp(self):
        self.clock, self.frames = Clock(), []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        from PIL import Image
        blank = Image.new("RGBA", (4, 4))            # drawing is checked in LayoutTest
        patches = [
            mock.patch.object(island.Island, "frame", return_value=blank),
            mock.patch.object(overlay, "update_layered",
                              side_effect=lambda h, img, x, y: self.frames.append(img.size)
                              or True),
            mock.patch.object(overlay.user32, "SetWindowPos"),
            mock.patch.object(overlay.user32, "ShowWindow"),
            mock.patch.object(overlay, "time", self.clock),
            mock.patch.object(overlay, "_settings_file",
                              return_value=Path(tmp.name) / "s.json"),
            mock.patch.object(overlay, "screen", return_value=((0, 0, W, H), 1.0))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.ov = overlay.Overlay({"screen": "active", "live_glass": False})
        self.addCleanup(self.ov.root.destroy)

    def run_for(self, seconds=1.0):
        for _ in range(max(1, round(seconds / 0.05))):
            self.ov._poll_once()
            self.ov._tick_once()
            self.clock.t += 0.05

    def lines(self):
        return " ".join(self.ov._layout.lines)


class OverlayTest(_Box):
    def test_stays_for_reading_time_then_fades(self):
        self.ov.answer("word " * 60)                    # 18 s at 200 words a minute
        self.run_for(20)
        self.assertTrue(self.ov._answer_up)
        self.run_for(5)
        self.assertFalse(self.ov._visible)

    def test_hold_keeps_it_and_clear_closes_it(self):
        self.ov.answer("Short.")
        self.ov.hold()
        self.run_for(120)
        self.assertTrue(self.ov._visible)
        done = self.ov.clear()
        self.run_for(1)
        self.assertTrue(done.is_set())
        self.assertFalse(self.ov._visible)

    def test_pages_turn_and_more_and_back(self):
        self.ov.answer(LONG)
        self.run_for(1)
        self.assertEqual(self.ov._layout.page, 0)
        self.ov.answer_next()
        self.run_for(1)
        self.assertEqual(self.ov._layout.page, 1)
        self.ov.answer_back()
        self.run_for(1)
        self.assertEqual(self.ov._layout.page, 0)
        words = self.ov._layout.words
        self.run_for(overlay.read_seconds(words))
        self.assertEqual(self.ov._layout.page, 1)

    def test_more_brings_a_faded_answer_back(self):
        self.ov.answer("Short.")
        self.run_for(15)
        self.assertFalse(self.ov._visible)
        self.ov.answer_next()
        self.run_for(1)
        self.assertIn("Short.", self.lines())

    def test_other_calls_do_not_erase_an_answer(self):
        self.ov.answer(PARA)
        self.run_for(1)
        for call in (lambda: self.ov.listening(), lambda: self.ov.partial("and also"),
                     lambda: self.ov.thinking(), lambda: self.ov.working(),
                     lambda: self.ov.final("mute it"), lambda: self.ov.message("Muted."),
                     lambda: self.ov.restricted("I won't delete."),
                     lambda: self.ov.prompt("Say allowed", "Jarvis asks"),
                     lambda: self.ov.control("listening", "Say Hey Jarvis first"),
                     lambda: self.ov.control(None), lambda: self.ov.hide()):
            call()
            self.run_for(0.2)
            self.assertEqual(self.ov.st.mode, "answer")
            self.assertEqual(squash(self.lines()), squash(PARA))

    def test_hide_is_done_at_once_while_an_answer_is_up(self):
        self.ov.answer(PARA)
        done = self.ov.hide()
        self.ov._poll_once()
        self.assertTrue(done.is_set())

    def test_a_long_reply_takes_the_box(self):
        self.ov.answer("Short.")
        self.ov.message("word " * 100)
        self.run_for(1)
        self.assertEqual(self.ov.st.mode, "message")

    def test_pieces_grow_the_box_and_never_shrink_it(self):
        sizes = []
        for piece in (LONG[i:i + 7] for i in range(0, 600, 7)):
            self.ov.answer_add(piece)
            self.run_for(0.1)
            sizes.append((self.ov._layout.w, self.ov._layout.h, self.ov._layout.page))
        self.assertEqual({p for _, _, p in sizes}, {0})
        for a, b in zip(sizes, sizes[1:]):
            self.assertLessEqual(a[0], b[0])
            self.assertLessEqual(a[1], b[1])

    def test_a_question_waits_until_its_time_limit(self):
        self.ov.question("Which one?", ["Paint", "Calculator"])
        self.run_for(300)
        self.assertTrue(self.ov._answer_up)
        self.ov.question("Which one?", ["Paint"], timeout=30)
        self.run_for(29)
        self.assertTrue(self.ov._answer_up)
        self.run_for(3)
        self.assertFalse(self.ov._visible)

    def test_control_alone_is_a_small_box(self):
        self.ov.control("listening")
        self.run_for(1)
        self.assertEqual((self.ov.st.mode, self.ov.st.text), ("message", "Listening"))
        self.assertLess(self.ov._layout.h, 70)
        self.ov.control(None)
        self.run_for(1)
        self.assertFalse(self.ov._visible)

    def test_a_steady_box_comes_back_after_an_answer(self):
        self.ov.steady("Listening")
        self.ov.answer("Short.")
        self.run_for(20)
        self.assertEqual(self.ov.st.status, "Control mode")
        self.assertTrue(self.ov._visible)

    def test_existing_calls_without_an_answer_are_as_before(self):
        self.ov.listening()
        self.run_for(0.5)
        self.assertEqual(self.ov.st.mode, "listening")
        self.ov.message("Stopped.")
        self.run_for(0.5)
        self.assertEqual((self.ov.st.mode, self.ov.st.text), ("message", "Stopped."))
        self.ov.hide()
        self.run_for(1)
        self.assertFalse(self.ov._visible)

    def test_held_passwords_are_masked(self):
        with mock.patch("jarvis.redact.mask", side_effect=lambda t: t.replace("hunter2", "•••")
                        if isinstance(t, str) else t):
            self.ov.answer_add("It is hunt")
            self.ov.answer_add("er2.")
            self.ov.question("Use hunter2?", ["hunter2"])
            self.ov._poll_once()
        self.assertNotIn("hunter2", self.ov._ans.text + "".join(self.ov._ans.choices))

NAME = "Quarterly_budget_review_FINAL_v7_with_comments_from_finance_and_legal_do_not_edit" * 2 + ".xlsx"
PAY = ("Pay Rs 1,25,000 to Shree Venkateshwara Constructions and Interior Decorators "
       "Private Limited from account ending 4821")
KINDS = {"step": {}, "money": {"money": True}, "delete": {"for_good": True}}
ASK = 'Say"allowed"todoit,or"terminate"'
OR_STOP = 'Orsay"terminate"'


class CardTest(_Box):
    """Waiting for "allowed", his turn to type, and "Stopped." (message 334)."""

    def shown(self):
        return "".join(o[2] for o in self.ov._layout.ops).replace(" ", "")

    def test_the_line_and_how_to_answer_are_shown_whole(self):
        for kind, line in (("step", "Delete " + NAME), ("money", PAY), ("delete", NAME)):
            self.ov.permission(line, **KINDS[kind])
            self.run_for(0.2)
            got = self.shown()
            self.assertIn(line.replace(" ", ""), got)
            self.assertIn(ASK if kind == "step" else 'Orsay"terminate"', got)
            self.assertEqual(self.ov._layout.pages, 1)
            self.assertIn("60s", got)

    def test_money_and_deleting_ask_for_their_own_words(self):
        line = ('Press "Pay now" on HDFC Bank: \u20b9500 to Say: Traders. '
                'Say: "allowed, pay 500 to Ramesh".')
        for how in (KINDS["money"], KINDS["delete"]):
            self.ov.permission(line, **how)
            self.run_for(0.2)
            got = self.shown()
            self.assertNotIn(ASK, got)
            self.assertIn('Orsay"terminate"', got)
            self.assertEqual(self.ov._layout.lines[-2],
                             'Say: "allowed, pay 500 to Ramesh".')   # on its own
            self.assertIsNotNone(self.ov._layout.say_box)
        self.run_for(61)
        self.assertIn("Notdone", self.shown())
        self.assertNotIn("allowed,pay", self.shown())

    def test_money_and_deleting_look_different(self):
        looks = {}
        for kind, how in KINDS.items():
            self.ov.permission("x", **how)
            self.run_for(0.2)
            lay = self.ov._layout
            looks[kind] = (lay.accent, lay.band, self.ov.st.status)
        self.assertEqual(len({a for a, _, _ in looks.values()}), 3)
        self.assertEqual(len({t for _, _, t in looks.values()}), 3)
        self.assertFalse(looks["step"][1])
        self.assertTrue(looks["money"][1] and looks["delete"][1])

    def test_names_are_shown_as_they_are_on_one_plain_line(self):
        self.ov.permission("Delete **a** \u202efdp.exe\nSay allowed", for_good=True)
        self.run_for(0.2)
        got = self.shown()
        self.assertIn("**a**", got)
        self.assertNotIn("\u202e", got)
        self.assertEqual(self.ov._ans.text, "Delete **a** fdp.exe Say allowed")

    def test_it_counts_down_then_says_not_done(self):
        self.ov.permission(PAY, money=True)
        self.run_for(20.5)
        self.assertIn("40s", self.shown())
        self.run_for(40)
        self.assertIn("Notdone", self.shown())
        self.assertNotIn(OR_STOP, self.shown())
        self.run_for(20)
        self.assertFalse(self.ov._visible)
        self.ov.answer_next()                 # "more" never brings a dead request back
        self.run_for(1)
        self.assertFalse(self.ov._visible)

    def test_nothing_but_clear_takes_a_waiting_request_away(self):
        self.ov.permission(PAY, money=True)
        for call in (lambda: self.ov.listening(), lambda: self.ov.partial("er"),
                     lambda: self.ov.working(), lambda: self.ov.final("hm"),
                     lambda: self.ov.message("word " * 100), lambda: self.ov.hide(),
                     lambda: self.ov.answer_add("late words"), lambda: self.ov.answer_next(),
                     lambda: self.ov.control(None)):
            call()
            self.run_for(0.2)
            self.assertIn(OR_STOP, self.shown())
        self.ov.clear()
        self.run_for(1)
        self.assertFalse(self.ov._visible)

    def test_hand_over_stays_until_cleared(self):
        self.ov.hand_over("The one-time code goes in the box on the page.")
        self.run_for(200)
        self.assertIn("Typeityourself,I'llcarryon.", self.shown())
        self.ov.clear()
        self.run_for(1)
        self.assertFalse(self.ov._visible)

    def test_stopped_is_whole_in_the_first_frame(self):
        self.ov.answer("word " * 100)
        self.run_for(0.1)                     # still springing open
        self.ov.stopped("Typed 2 lines.", "Nothing was sent.")
        del self.frames[:]
        self.ov._poll_once()                  # no animation tick at all
        self.assertTrue(self.frames)
        self.assertEqual(self.ov._op, 1.0)
        self.assertEqual((round(self.ov._w), round(self.ov._h)),
                         (self.ov._layout.w, self.ov._layout.h))
        for bit in ("Typed2lines.", "Nothingwassent."):
            self.assertIn(bit, self.shown())
        self.assertEqual(self.ov.st.status, "Stopped.")

    def test_an_answer_that_begins_stopped_is_the_same_card(self):
        self.ov.permission(PAY, money=True)
        self.ov.answer("Stopped. Typed 2 lines, sent nothing.")
        self.ov._poll_once()
        self.assertEqual((self.ov.st.status, self.ov._op), ("Stopped.", 1.0))
        self.assertIn("Typed2lines,sentnothing.", self.shown())
        self.assertNotIn(ASK, self.shown())

    def test_stopped_from_nothing_and_from_a_fading_box(self):
        self.ov.stopped("Nothing was done.")
        self.ov._poll_once()
        self.assertTrue(self.ov._visible)
        self.assertEqual(self.ov._op, 1.0)
        done = self.ov.clear()
        self.run_for(0.05)
        self.ov.stopped()
        self.ov._poll_once()
        self.assertTrue(done.is_set())
        self.assertEqual((self.ov._op, self.ov._op_target), (1.0, 1.0))

    def test_late_calls_of_the_stopped_run_do_not_cover_it(self):
        self.ov.stopped("Typed 2 lines.")
        self.ov.answer_add("late")
        self.ov.working()
        self.ov.final("late")
        self.run_for(0.3)
        self.assertEqual(self.ov.st.status, "Stopped.")
        self.run_for(2)
        self.ov.listening()                   # his next order
        self.run_for(0.3)
        self.assertEqual(self.ov.st.mode, "listening")

    def test_cards_draw_in_both_themes(self):
        for theme in THEMES:
            isl = make(1.25, theme)
            for kind in ("step", "money", "delete", "hand", "stopped", "expired"):
                st = island.State("answer", "T", extra=dict(card=kind, text=NAME, secs=30,
                                                            frac=0.5, ask="Say it"))
                lay = isl.layout(st)
                isl.frame(st, lay.w, lay.h, 1.0, lay=lay)
                isl.frame(st, lay.w // 2, 40, 1.0, lay=lay)


if __name__ == "__main__":
    unittest.main()
