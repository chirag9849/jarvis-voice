"""The box says what happened, whole and in plain words (review 2026-12-25): Hindi drawn with
a font that has it, line breaks kept, a message up long enough to read, a failure in red, no
error names or file paths. Layouts and fakes only: nothing on screen, no waiting."""
import json
import threading
import unicodedata
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from jarvis import app as app_mod
from jarvis import island, summarize, wintext
from jarvis.tools import Failed, Plan

HINDI = "\u0915\u094b\u0908 \u0917\u093e\u0928\u093e \u0928\u0939\u0940\u0902 \u092e\u093f\u0932\u093e"
RAW = ("Error", "jarvis.log", "data/", "Exception", "Traceback")


class FakeOverlay:
    boxes = 0

    def __init__(self):
        self.shown = []

    def message(self, text, status="Jarvis", error=False, full=False):
        self.shown.append((text, error))

    def restricted(self, text, status="Restricted"):
        self.shown.append((text, True))

    def final(self, *a):
        pass

    working = thinking = final

    def hide(self):
        done = threading.Event()
        done.set()
        return done


def bare():
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    a.overlay, a.listener, a.control, a.dry_run = FakeOverlay(), None, None, False
    a._cancel = threading.Event()
    a._superseded = lambda: False
    a._cut_event = threading.Event
    a.memory = mock.Mock()
    a._duck = None
    a.tools = SimpleNamespace(agent_report=None)
    return a


def shown_for(text, **kw):
    a = bare()
    with mock.patch.object(app_mod.time, "sleep") as sleep:
        a._flash(text, **kw)
    return sleep.call_args[0][0]


class DrawnWholeTest(unittest.TestCase):
    def drawn(self, isl, st):
        out = []
        real, shaped = ImageDraw.ImageDraw.text, wintext.Font.draw

        def text(d, xy, t, *a, **kw):
            out.append((xy, t, kw["font"], kw.get("anchor")))
            return real(d, xy, t, *a, **kw)

        def windows(f, d, xy, t, fill):              # other scripts: Windows draws them
            out.append((xy, t, f, None))
            return shaped(f, d, xy, t, fill)
        with mock.patch.object(ImageDraw.ImageDraw, "text", text), \
                mock.patch.object(wintext.Font, "draw", windows):
            lay = isl.layout(st)
            isl.frame(st, lay.w, lay.h, 1.0, lay=lay)
        return lay, out

    @unittest.skipUnless(island._named_font("Nirmala.ttc", 15), "needs Windows' Hindi font")
    def test_hindi_is_drawn_with_a_font_that_has_it(self):
        for scale in (1.0, 1.25, 1.5):
            for theme in ("glass", "sui"):
                isl = island.Island(scale, max_w=1800, theme=theme, screen_w=1920, screen_h=1040)
                st = island.State("message", "Jarvis", f"{HINDI} \u00b7 Song",
                                  action=f"\u25b6 Spotify \u00b7 {HINDI}")
                lay, ops = self.drawn(isl, st)
                for (x, _y), t, f, _a in ops:
                    self.assertEqual([c for c in t if c.strip() and not island._has(f, c)], [],
                                     (scale, theme, t))
                    self.assertLessEqual(x + f.getlength(t), lay.w + isl.pad + 1)

    @unittest.skipUnless(island._named_font("Nirmala.ttc", 15), "needs Windows' Indian font")
    def test_tamil_and_telugu_are_drawn_too(self):       # a hearing in the wrong language
        for ch in "\u0baa\u0c15":
            self.assertTrue(island._has(island._font_for(ch, island.font(15)), ch))

    def test_line_breaks_are_kept_without_asking_for_them(self):
        isl = island.Island(1.25, max_w=1800, screen_w=1920, screen_h=1040)
        lay = isl.layout(island.State("message", "Jarvis", "One thing.\nTwo things.\nThree."))
        self.assertEqual(lay.lines, ["One thing.", "Two things.", "Three."])


SCRIPTS = {"Chinese": "\u5468\u6770\u4f26 \u6674\u5929", "Japanese": "\u7c73\u6d25\u7384\u5e2b \u3053\u3093\u306b\u3061\u306f",
           "Korean": "\ubc29\ud0c4\uc18c\ub144\ub2e8 \ubd04\ub0a0", "Bengali": "\u0986\u09ae\u09bf \u09a4\u09cb\u09ae\u09be\u09af\u09bc",
           "Tamil": "\u0b95\u0bca\u0bb2\u0bb5\u0bc6\u0bb1\u0bbf", "Gujarati": "\u0a95\u0abf\u0ab6\u0acb\u0ab0",
           "Punjabi": "\u0a2a\u0a70\u0a1c\u0a3e\u0a2c\u0a40", "Arabic": "\u0639\u0645\u0631\u0648 \u062f\u064a\u0627\u0628",
           "Thai": "\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35"}


@unittest.skipUnless(wintext.font("Nirmala UI", 15), "needs Windows' fonts and shaper")
class OtherScriptsTest(unittest.TestCase):
    """2026-12-25: empty boxes for Chinese, Japanese and Korean; vowel signs misplaced."""
    drawn = DrawnWholeTest.drawn

    def test_every_script_is_drawn_whole_with_a_font_that_has_it(self):
        words = " ".join(SCRIPTS.values())
        states = [island.State("message", t, t, action=t) for t in SCRIPTS.values()]
        states.append(island.State("answer", "Jarvis", extra=dict(text=words, note=words)))
        states.append(island.State("answer", "Jarvis", extra=dict(card="step", text=words,
                                                                  ask=words)))
        for theme in ("glass", "sui"):
            isl = island.Island(1.25, max_w=1800, theme=theme, screen_w=1920, screen_h=1040)
            for st in states:
                lay, ops = self.drawn(isl, st)
                for (x, _y), t, f, _a in ops:
                    self.assertEqual([c for c in t if c.strip() and not island._has(f, c)], [],
                                     (theme, t))
                    self.assertLessEqual(x + f.getlength(t), lay.w + isl.pad + 1, (theme, t))

    def test_letters_are_shaped_not_set_one_by_one(self):
        base = island.font(30)
        for text in ("\u0995\u09cd\u09b7", "\u0628\u0628\u0628\u0628"):   # a Bengali conjunct, joined Arabic
            (_, f), = island._runs(text, base)
            self.assertIsInstance(f, wintext.Font)
            self.assertLess(f.getlength(text), 0.9 * sum(f.getlength(c) for c in text), text)

    def test_arabic_words_read_right_to_left(self):
        one, two, f = "\u0639\u0645\u0631\u0648", "\u062f\u064a\u0627\u0628", island.font(20)
        # the box draws a whole phrase as one part, so Windows orders its words
        self.assertIn(f"{one} - 2 {two}", [t for t, _ in island._runs(f"Play {one} - 2 {two} now", f)])
        # an answer places word by word
        (segs, _w, plain), = island._wrap_runs(["Play", one, two, "now"], f, f, 1000)
        x = {t: at for at, t, _ in segs}
        self.assertLess(x["Play"], x[two])
        self.assertLess(x[two], x[one])
        self.assertLess(x[one], x["now"])
        self.assertEqual(plain, f"Play {one} {two} now")

    def test_action_icons_are_drawn_as_before(self):    # solid, from the symbol font
        isl = island.Island(1.25, max_w=1800, screen_w=1920, screen_h=1040)
        text_c, dim_c, accent_c = island.DARK_TEXT
        for label in ("\U0001f4f8  Screenshot", "\U0001f4c2  Open...", "\U0001f50a Volume 40%"):
            st = island.State("done", "Got it", "Done", action=label)
            lay = isl.layout(st)
            got = Image.new("RGBA", (lay.w, lay.h))
            isl._text(got, st, 0, 0, lay.w, lay.h, lay, True)
            line, = lay.action_lines                        # spaces already single
            want = Image.new("RGBA", (lay.w, lay.h))        # d8404e4's drawing
            d = ImageDraw.Draw(want)
            d.text((lay.text_x, lay.status_y), "Got it", font=lay.f_status, fill=dim_c)
            d.text((lay.text_x, lay.text_y), "Done", font=lay.f_text, fill=text_c)
            sym = island.symbol_font(lay.f_action.size)
            d.text((lay.text_x, lay.action_y), line[0], font=sym, fill=accent_c)
            d.text((lay.text_x + round(sym.getlength(line[0])), lay.action_y), line[1:],
                   font=lay.f_action, fill=accent_c)
            self.assertEqual(got.tobytes(), want.tobytes(), ascii(label))
            self.assertEqual(island._tlen(lay.f_action, line),
                             sym.getlength(line[0]) + lay.f_action.getlength(line[1:]))

    def test_an_emoji_family_stays_together(self):
        family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
        (t, f), = island._runs(family, island.font(20))
        self.assertEqual((t, f.getlength(t) < 2 * f.getlength("\U0001f468")), (family, True))

    def test_a_long_word_never_starts_a_line_with_a_vowel_sign(self):
        word = "\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35\u0e04\u0e23\u0e31\u0e1a" * 12
        for width in range(60, 90, 3):
            lines = island.Island._wrap(word, island.font(20), width)
            self.assertEqual("".join(lines), word)
            self.assertEqual([x for x in lines if unicodedata.category(x[0])[0] == "M"], [], width)

    def test_english_asks_windows_for_no_font(self):
        isl = island.Island(1.25, max_w=1800, screen_w=1920, screen_h=1040)
        st = island.State("message", "Jarvis", "Playing it \u00b7 \u20b93,499 \u2026", action="\u25b6 Spotify \u00b7 Song")
        with mock.patch.object(wintext, "font", side_effect=AssertionError("loaded")):
            self.drawn(isl, st)


class LongEnoughTest(unittest.TestCase):
    def test_a_short_sentence_stays_long_enough_to_read(self):
        for text in ("Opened Spotify, but couldn't start it. Press play there.",
                     "The video player isn't playing.", "Not confirmed, so I didn't do it."):
            self.assertGreaterEqual(shown_for(text), len(text.split()) / 3.0, text)
        self.assertEqual(shown_for("Stopped."), 1.4)          # a glance stays a glance

    def test_a_long_refusal_stays_long_enough_to_read(self):
        text = "I can't do that. " + "I never delete things or pay for anything. " * 4
        self.assertGreaterEqual(shown_for(text, restricted=True), len(text.split()) / 3.0)
        self.assertEqual(shown_for("I can't delete that.", restricted=True),
                         app_mod.Jarvis.RESTRICTED_S)


class FailureIsRedTest(unittest.TestCase):
    def test_a_confirmed_action_that_failed(self):
        for result, red in ((Failed("I couldn't close it."), True), ("Closed it.", False)):
            a = bare()
            a._give_way = lambda why: False
            a._run_plan = lambda plan, text: result
            a._ran = mock.Mock()
            confirm = SimpleNamespace(question="Close it?", resume=None, given=False)
            with mock.patch.object(app_mod.time, "sleep"):
                a._run_confirmed("allowed, allowed", "close it", confirm, {}, {})
            self.assertEqual(a.overlay.shown, [(str(result), red)])

    def test_steps_with_one_that_failed(self):
        a = bare()
        a.road = None
        a.cfg = {}
        a._plan_for = lambda name, args: Plan(name, lambda: None)
        a._pace = lambda *x: (0, 0)
        a._give_way = lambda name: False
        a._starts_media = lambda *x: False
        a._note_start = lambda *x: None
        a._ran = mock.Mock()
        results = iter(["Switched the tab.", Failed("It didn't start.")])
        a._run_plan = lambda plan, text, hide: next(results)
        a._second_try = lambda text, name, args, plan, result, *x, **k: (name, args, plan, result)
        steps = [{"tool": "one", "args": {}}, {"tool": "two", "args": {}}]
        with mock.patch.object(app_mod.time, "sleep"):
            a._run_steps("do both", steps, 0, None, {}, {})
        self.assertEqual(a.overlay.shown, [("Switched the tab. It didn't start.", True)])


    def test_the_next_command_is_not_red_after_a_failure(self):
        from jarvis import overlay
        o = overlay.Overlay.__new__(overlay.Overlay)
        o.st = island.State("message", "Jarvis", "It didn't start.", error=True)
        o._next_order = lambda: False
        o._set = lambda **kw: o.st.__dict__.update(kw)
        o._do_thinking("pause")
        self.assertFalse(o.st.error)


class OwnFailureTest(unittest.TestCase):
    """app.own_failure: Jarvis's own "it didn't work" lines that come back as plain text."""
    FAILED = [
        ("media", {}, "The video player didn't pause, even after I clicked."),
        ("media", {}, "Netflix didn't start. Press play there."),
        ("media", {}, "It didn't start, and I couldn't bring it up. Press play there."),
        ("media", {}, "No video player is open."),
        ("app_control", {"app": "video player"}, "The video player didn't go full screen."),
        ("window", {"app": "brave"}, "Brave didn't move: it is still on screen 2."),
        ("window", {"app": "rekordbox"}, "Rekordbox didn't come to the front."),
        ("window_ctl", {}, "Task Manager runs as administrator, so Windows doesn't let me move it. "
                           "Win + Shift + arrow does."),
        ("window", {}, "That window isn't responding."),
        ("window", {"app": "Jukebox"}, "I couldn't find Jukebox."),
        ("app_control", {"app": "netflix"}, "Netflix isn't open in Brave."),
        ("app_control", {"app": "spotify"}, "Couldn't bring the app to the front."),
        ("window", {}, "Screen 4 isn't on. Windows only sees 1 and 2 and 3."),
        ("open_app", {"name": "rekordbox"},
         "rekordbox hasn't opened a window yet, so I didn't move anything."),
        ("volume", {}, "Spotify isn't playing any sound, so it has no volume to set."),
        ("audio_output", {}, "Windows didn't switch the sound to WH-1000XM4 headphones."),
    ]
    NOT = [
        ("answer", {}, "I couldn't find anything about the trip in your notes."),
        ("answer", {}, "Netflix didn't start. Press play there."),            # an answer
        ("summarize", {}, "The video player didn't pause."),                  # a page's words
        ("screen_task", {}, "Netflix didn't start. Press play there."),       # may quote the screen
        ("window", {"app": "Jukebox"}, "I couldn't find the money."),
        ("window", {}, "The Bridge Didn't Fall didn't move."),                # a window's title
        ("window", {}, "Mom: Netflix didn't start. Press play there."),       # a message
        ("media", {}, "Netflix didn't start. Press play there. And more."),
        ("media", {}, "The video player is already playing."),
        ("media", {}, "The video player isn't playing."),                     # as he wanted
        ("app_control", {}, "It's already full screen."),
        ("window", {}, "Brave is on screen 2, but it didn't go back to full screen."),  # it moved
        ("media", {}, ""), ("media", {}, None),
    ]

    def test_only_jarvis_own_lines(self):
        for want, rows in ((True, self.FAILED), (False, self.NOT)):
            for tool, args, said in rows:
                self.assertIs(app_mod.own_failure(tool, args, said), want, (tool, said))

    def test_the_lines_are_still_what_the_code_says(self):
        from pathlib import Path
        src = "".join((Path(app_mod.__file__).parent / f"{m}.py").read_text("utf-8")
                      for m in ("tools", "control", "browser", "streaming_flow"))
        src = " ".join(src.replace('"', " ").replace(" f ", " ").split())
        for part in ("didn't move: it isn't answering.", "didn't move: it is still minimised.",
                     "it is still on screen", "go back to its normal size", "come to the front",
                     "isn't responding.", "hasn't opened a window yet, so I didn't move anything.",
                     "so it has no volume to set.", "Windows didn't switch the sound to",
                     "didn't go full screen.", "No video player is open.", "Press play there.",
                     "I couldn't tell which window to move.", "Netflix isn't open any more.",
                     "I couldn't move it: the game that is running is in front.",
                     "I couldn't read the volume, so I left it as it is.",
                     "Couldn't bring the app to the front.", "The tab changed, so I stopped.",
                     "The app isn't in front any more, so I stopped.", "I couldn't find {app or",
                     "No YouTube video is open in Brave.", "Spotify didn't open.",
                     "That app can't skip from here.", "isn't on. Windows only sees"):
            self.assertIn(part, src)

    def test_the_box_is_red_and_the_log_stays(self):
        a = bare()
        a.road, a.cfg = None, {}
        a._plan_for = lambda name, args: Plan(name, lambda: None)
        a._pace = lambda *x: (0, 0)
        a._give_way = lambda name: False
        a._starts_media = lambda *x: False
        a._note_start = lambda *x: None
        a._ran = mock.Mock()
        said = "Netflix didn't start. Press play there."
        results = iter([said, None])
        a._run_plan = lambda plan, text, hide: next(results)
        entry = {}
        with mock.patch.object(app_mod.time, "sleep"):
            a._run_steps("do both", [{"tool": "media", "args": {}}, {"tool": "volume", "args": {}}],
                         0, None, entry, {})
        self.assertEqual(a.overlay.shown, [(said, True)])
        self.assertEqual(entry["outcome"], f"done: {said}")       # learning reads it


class PlainWordsTest(unittest.TestCase):
    def plain(self, text):
        self.assertEqual([w for w in RAW if w in text], [], text)

    def test_the_brain_failed(self):
        a = bare()
        a.road = None
        with mock.patch.object(app_mod.time, "sleep"), \
                mock.patch.object(app_mod.log, "exception"):
            a._brain_failed("do it", {}, 0.0, ConnectionError("x"))
        self.plain(a.overlay.shown[0][0])

    def test_a_command_or_an_answer_that_crashed(self):
        a = bare()
        a._reply_ask_again = lambda *x: False
        a._pick_reply = lambda *x: None

        def boom(_text):
            raise RuntimeError("x")
        with mock.patch.object(app_mod.time, "sleep"), \
                mock.patch.object(app_mod.log, "exception"):
            a._answer_module("yes", {"on_answer": boom, "question": "Which?"}, {}, {})
        self.plain(a.overlay.shown[0][0])
        self.assertTrue(a.overlay.shown[0][1])                # red: it did not happen

    def test_second_brain_and_the_speaker(self):
        from jarvis import phoneir, secondbrain
        with mock.patch.object(secondbrain, "is_running", return_value=False), \
                mock.patch.object(secondbrain, "command", return_value=[__file__]), \
                mock.patch.object(secondbrain, "folder",
                                  return_value=__import__("pathlib").Path(__file__).parent), \
                mock.patch.object(secondbrain, "enabled", return_value=True), \
                mock.patch.object(secondbrain, "popen", side_effect=OSError("x")), \
                mock.patch.object(secondbrain.log, "exception"):
            said = secondbrain.start()
        self.assertIn("couldn't start", said)
        self.plain(said)
        online = {"device": {"isOnline": True}}
        with mock.patch.object(phoneir, "_device_id", return_value="0" * 24), \
                mock.patch.object(phoneir, "_read_var", return_value="k"), \
                mock.patch.object(phoneir, "_call", side_effect=[(200, online), (500, {})]):
            with self.assertRaises(app_mod.ToolError) as e:
                phoneir.run_scene("speaker", "On")
        self.assertEqual(str(e.exception), "Sinric Pro didn't take it.")

    def test_summarize(self):
        for err in (RuntimeError("x"), json.JSONDecodeError("Expecting value", "", 0),
                    KeyError("Title")):
            with mock.patch.object(summarize, "_on", True), \
                    mock.patch.object(summarize, "_front", side_effect=err):
                said = summarize.run("this")
            self.plain(said)
            self.assertNotIn("Expecting", said)
            self.assertNotEqual(said, "Title")


if __name__ == "__main__":
    unittest.main()
