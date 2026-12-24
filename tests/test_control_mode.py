"""Control mode's rules (jarvis.control_mode), with a made-up judge: no sound, no network,
no window. The cases are the owner's list of 2026-12-22."""
import sys
import unittest

from jarvis import control_mode as cm
from jarvis import split, turn
from jarvis.listener import DANGLING


def judge(text):
    """Stands in for today's lanes and evidence checks: whole requests only."""
    t = cm.plain(text)
    if t.startswith("volume ") or t in ("volume up", "awaaz kam karo", "pause the video", "next song"):
        return cm.Request(key=t, quick=True, closed=True)
    if t in ("minimize spotify", "open spotify"):
        return cm.Request(key=t, quick=True, window="spotify")
    if split.reads_as_request(text) and not t.startswith(("what do you", "do you")):
        return cm.Request(key=t, window="brave" if "youtube" in t else "?")
    return None


class Base(unittest.TestCase):
    cfg = None

    def setUp(self):
        self.s = cm.Session(judge, lambda t: turn.extra(t, DANGLING) > 0, self.cfg)
        self.t, self.uid = 100.0, 0
        self.say("Hey Jarvis, open control mode", wake=True)
        self.assertTrue(self.s.on)

    def say(self, text, after=2.0, alt=None, **kw):
        self.t += after
        self.uid += 1
        kw.setdefault("uid", self.uid)
        return self.s.hear(cm.Heard(text, self.t, self.t + 1, alt=text if alt is None else alt,
                                    **kw))

    def what(self, out):
        return [d.what for d in out]

    def start(self, text="find cat videos on YouTube", **kw):
        self.say(text, **kw)
        t = self.s.next()
        self.assertEqual(t.words, text)
        return t


class PhraseTest(unittest.TestCase):
    """His trial of 22 Dec 2026: the free recogniser wrote "Open control mode" as "Open
    control" and "Open control mutes.", and "exit control mode" never got through."""

    def test_open_as_it_was_heard(self):
        for t in ("Open control mode.", "Open control", "Open control mutes.", "open controls",
                  "Hey Jarvis, start the control mood", "opening control mode", "control mode on"):
            self.assertEqual(cm.meaning(t)[0], "start", t)
        for t in ("open control panel", "open the control center", "open mission control",
                  "control the volume", "open remote desktop"):
            self.assertNotEqual(cm.meaning(t)[0], "start", t)
        for t in ("open control settings", "open Controller Ultimate"):
            self.assertNotEqual(cm.meaning(t)[0], "start", t)
        self.assertTrue(cm.opens("Open call room.", "open control mode"))
        self.assertTrue(cm.opens("Open control mutes.", ""))
        self.assertFalse(cm.opens("Open control panel.", "open control mode"))

    def test_exit_as_it_may_be_heard(self):
        for t in ("exit control mode", "Exist control mode.", "exit control", "exit controls",
                  "close control mode", "stop control mode", "turn of control mood",
                  "and control mode", "get out of control mode", "exit", "exit mode",
                  "stop listening", "control mode off", "control mode band karo",
                  "Hey Jarvis exit control mutes", "please exit the control mode now"):
            self.assertEqual(cm.meaning(t)[0], "end", t)
        for t in ("exit full screen", "close control panel", "close the control center",
                  "stop the music", "exit the game", "and control", "stop"):
            self.assertNotEqual(cm.meaning(t)[0], "end", t)

    def test_more_ways_out_and_sentences_that_stay_in(self):
        for t in ("shut down control mode", "kill control mode", "exit out of control mode",
                  "control mode close karo"):
            self.assertEqual(cm.meaning(t)[0], "end", t)
        for t in ("remind me to close control mode tomorrow", "how can I exit control mode",
                  "can I exit control mode", "end the session", "turn off remote control",
                  "exit full screen", "close the session"):
            self.assertNotEqual(cm.meaning(t)[0], "end", t)
            self.assertFalse(cm.leaves(t), t)
        self.assertFalse(cm.leaves("remind me to exit control mode"))
        self.assertTrue(cm.leaves("la la shut down control mode"))
        self.assertTrue(cm.leaves("la la exit control"))

    def test_exit_on_live_text_at_the_end_of_anything(self):
        for t in ("exit control mode", "la la la exit control mode", "jarvis exit control mood"):
            self.assertTrue(cm.leaves(t), t)
        for t in ("exit", "don't exit control mode", "exit control mode is what",
                  "how to exit control mode", "you say exit control mode"):
            self.assertFalse(cm.leaves(t), t)

    def test_hinglish_exits(self):
        for t in ("control mode ko band karo", "band karo control mode", "control mode off karo",
                  "exit karo", "control mode se bahar niklo", "Control Mode Band Carrow."):
            self.assertEqual(cm.meaning(t)[0], "end", t)

    def test_a_sentence_that_ends_with_the_exit_leaves_unless_it_only_mentions_it(self):
        for t in ("did you exit control mode", "she wants to exit control mode",
                  "what happens if you exit control mode", "remind me to exit control mode",
                  "he said exit control mode", "exit control mode later"):
            self.assertFalse(cm.leaves(t), t)
        for t in ("please exit control mode", "Hey Jarvis exit control mode",
                  "control mode ko band karo", "yes arre yaar it's not working exit control mode",
                  "I want to exit control mode", "nice day today, exit control mode"):
            self.assertTrue(cm.leaves(t), t)
        judge = lambda w: "r" if w.startswith("open ") else None
        self.assertTrue(cm.leaves("open notepad exit control mode", judge))
        self.assertEqual(cm.exit_lead("open notepad exit control mode", judge), "open notepad")
        self.assertTrue(cm.leaves("open notepad exit control mode"))
        self.assertEqual(cm.exit_lead("yes exit control mode", judge), "")


class NegatedExitTest(unittest.TestCase):
    def test_panel_and_trailing_negation_do_not_leave(self):
        for said in ("exit control panel", "control mode band MAT karo", "exit control mode mat",
                     "exit control mode nahi", "don't exit control mode", "don't you exit control mode",
                     "never ever exit control mode", "exit controls menu"):
            self.assertFalse(cm.leaves(said), said)
            self.assertNotEqual(cm.meaning(said)[0], "end", said)
        self.assertTrue(cm.leaves("exit control mode"))


class HeardOnceTest(Base):
    """"I had to tell it multiple times": of 83 real commands only 41 got through, mostly
    because both hearings had to agree."""

    def test_the_main_hearing_is_enough(self):
        self.assertEqual(self.what(self.say("open the downloads folder", alt="hope and the")),
                         ["run"])

    def test_the_second_hearing_goes_to_claude_with_the_first(self):
        self.say("hope the downloads folder", alt="open the downloads folder")
        t = self.s.next()
        self.assertEqual((t.words, t.alt),
                         ("hope the downloads folder", "open the downloads folder"))

    def test_talk_in_both_is_still_nothing(self):
        self.assertEqual(self.say("so he told me", alt="so he sold me"), [])

    def test_never_against_a_dont_in_either(self):
        self.assertEqual(self.say("play the song", alt="don't play the song"), [])

    def test_the_second_one_means_what_just_happened(self):
        a = self.start()
        self.s.finish(a.gen, self.t)
        self.assertEqual(self.what(self.say("the second one")), ["run"])
        t = self.s.next()
        self.assertEqual((t.words, t.about), ("the second one", a.words))
        self.s.finish(t.gen, self.t)
        self.say("that one", after=60)
        self.assertIsNone(self.s.next())                  # too long ago

    def test_a_queued_one_can_go_beside(self):
        a = self.start()
        self.say("remind me to call the bank")
        t = self.s.waiting[0]
        self.assertTrue(self.s.beside_now(t))
        self.assertEqual((self.s.waiting, self.s.current), ([], a))
        self.assertTrue(self.s.alive(t.gen))
        self.assertFalse(self.s.beside_now(t))            # once


class CommandsTest(Base):
    def test_two_commands_back_to_back(self):
        a = self.start()
        self.assertEqual(self.what(self.say("open the downloads folder")), ["box"])
        self.assertIsNone(self.s.next())                  # one at a time
        self.assertEqual(self.s.before_step(a.gen), "go")     # the first one goes on
        self.assertEqual(self.what(self.s.finish(a.gen, self.t)), ["run"])
        self.assertEqual(self.s.next().words, "open the downloads folder")
        self.assertIsNone(self.s.next())                  # each is handed out once

    def test_the_same_utterance_never_counts_twice(self):
        self.say("open the downloads folder", uid=50)
        self.assertEqual(self.say("open the downloads folder", uid=50), [])
        self.assertEqual(len(self.s.waiting), 1)

    def test_a_quick_one_runs_beside_the_task(self):
        a = self.start()
        out = self.say("volume 40")
        self.assertEqual(self.what(out), ["beside"])
        self.assertEqual(self.s.before_step(out[0].gen), "go")
        self.assertEqual(self.s.before_step(a.gen), "go")
        self.s.finish(out[0].gen, self.t)
        b = self.start_same_window()
        self.assertEqual(self.what(b), ["box"])           # the task's own window: in order

    def test_pause_waits_for_the_song_it_is_about(self):
        a = self.start()
        self.s.current.words = "play Kesariya"
        self.assertEqual(self.what(self.say("pause")), ["box"])
        self.assertEqual([t.words for t in self.s.waiting], ["pause"])

    def start_same_window(self):
        self.s.current.window = "spotify"
        return self.say("minimize Spotify")

    def test_an_addition_comes_right_after_the_running_task(self):
        self.start()
        self.say("open the downloads folder")
        self.say("and then turn on subtitles")
        self.assertEqual([t.words for t in self.s.waiting],
                         ["turn on subtitles", "open the downloads folder"])
        self.assertEqual(self.s.waiting[0].about, "find cat videos on YouTube")

    def test_wake_said_three_times_during_one_task(self):
        a = self.start()
        for t in ("open the downloads folder", "find a dal recipe", "show me the weather"):
            out = self.say(f"Hey Jarvis, {t}", wake=True)
            self.assertNotIn("cancel", self.what(out))
            self.assertEqual(self.s.before_step(a.gen), "go")
        self.say("Hey Jarvis", wake=True)                 # nothing after it: nothing happens
        self.assertEqual(self.s.before_step(a.gen), "go")
        did = []
        self.s.finish(a.gen, self.t)
        while (t := self.s.next()) is not None:
            did.append(t.words)
            self.s.finish(t.gen, self.t)
        self.assertEqual(did, ["open the downloads folder", "find a dal recipe",
                               "show me the weather"])

    def test_a_full_queue_says_so(self):
        self.start()
        for k in range(10):
            self.say(f"find recipe number {k} please")
        self.assertIn("Too many", self.say("find one more recipe")[0].text)
        self.assertEqual(len(self.s.waiting), 10)


class ChangeTest(Base):
    def test_a_correction_while_a_step_runs(self):
        a = self.start()
        self.assertEqual(self.s.before_step(a.gen), "go")
        out = self.say("No, the other one.")
        self.assertEqual(self.what(out), ["cancel", "run"])
        self.assertEqual(out[0].gen, a.gen)
        self.assertEqual(self.s.before_step(a.gen), "stop")       # never both
        self.assertEqual(self.what(self.s.did(a.gen, "clicked", undo="back")), ["undo"])
        b = self.s.next()
        self.assertEqual((b.words, b.about), ("the other one.", a.words))
        self.assertEqual(self.s.before_step(b.gen), "look")       # from a fresh picture
        self.assertEqual(self.s.before_step(b.gen), "go")
        self.assertIsNone(self.s.next())

    def test_undo_only_when_every_step_has_one(self):
        a = self.start()
        self.s.did(a.gen, "volume", undo="u1")
        self.s.did(a.gen, "window", undo="u2")
        out = self.say("no, open the downloads folder")
        self.assertEqual(out[1].undo, ("u2", "u1"))
        a = self.s.next()
        self.s.did(a.gen, "x", undo="u1")
        self.s.did(a.gen, "clicked")
        out = self.say("no, open the music folder")
        self.assertEqual(self.what(out), ["cancel", "run"])
        self.assertEqual(self.s.next().done, ["x", "clicked"])

    def test_a_correction_of_what_just_finished_but_not_of_long_ago(self):
        a = self.start()
        self.s.finish(a.gen, self.t)
        self.say("no, the second one")
        self.assertEqual(self.s.next().about, a.words)
        self.s.finish(self.s.current.gen, self.t)
        self.assertEqual(self.say("no, the second one", after=60), [])

    def test_talk_to_someone_else_corrects_nothing(self):
        a = self.start()
        for t in ("No, I don't think so.", "Actually we should eat.", "Sorry.",
                  "Yeah okay.", "No problem.", "Actually the food is here already now okay"):
            self.assertEqual(self.say(t), [], t)
            self.assertEqual(self.s.before_step(a.gen), "go", t)

    def test_stop_then_a_new_command(self):
        a = self.start()
        self.say("open the downloads folder")
        out = self.say("stop")
        self.assertEqual(self.what(out), ["cancel", "stopped"])
        self.assertTrue(self.s.on)
        self.assertEqual(self.s.before_step(a.gen), "stop")
        self.assertEqual(self.s.waiting, [])              # "stop" drops the queue (message 334)
        self.assertIsNone(self.s.next())
        self.say("find a dal recipe")
        b = self.s.next()
        self.assertEqual(b.words, "find a dal recipe")
        self.s.finish(b.gen, self.t)
        self.assertIsNone(self.s.next())

    def test_wait_keeps_the_queue_for_continue(self):
        a = self.start()
        self.say("open the downloads folder")
        out = self.say("wait")
        self.assertEqual(self.what(out), ["cancel", "box"])
        self.assertIn("open the downloads folder", out[1].text)
        self.assertEqual(self.s.before_step(a.gen), "stop")
        self.assertIsNone(self.s.next())
        self.say("continue")
        self.assertEqual(self.s.next().words, "open the downloads folder")

    def test_every_way_to_stop(self):
        for t in ("terminate", "Stop.", "Wait!", "cancel that", "no wait", "ruko", "never mind"):
            a = self.start()
            self.assertIn("cancel", self.what(self.say(t)), t)
            self.assertEqual(self.s.before_step(a.gen), "stop", t)
        a = self.start()
        self.assertEqual(self.what(self.say("terminate", pc_sound=True)), ["cancel", "stopped"])
        a = self.start()
        self.assertEqual(self.what(self.s.terminate()), ["cancel", "stopped"])

    def test_stop_the_music_is_a_request(self):
        a = self.start()
        self.say("stop the music")
        self.assertEqual(self.s.before_step(a.gen), "go")

    def test_cancel_everything_and_exit(self):
        a = self.start()
        self.say("open the downloads folder")
        self.assertEqual(self.what(self.say("cancel everything")), ["cancel", "box"])
        self.assertEqual((self.s.waiting, self.s.on), ([], True))
        a = self.start()
        self.assertEqual(self.what(self.say("exit control mode")), ["cancel", "off"])
        self.assertEqual(self.s.before_step(a.gen), "stop")
        self.assertEqual(self.say("volume 40"), [])
        self.assertEqual(self.say("open control mode"), [])       # needs "Hey Jarvis"
        self.say("Hey Jarvis, remote control mode", wake=True)
        self.assertEqual(self.what(self.say("shut down")), ["off", "shut_down"])

    def test_exit_works_whatever_else_is_going_on(self):
        for kw in ({"pc_sound": True}, {"elsewhere": "call"}, {"own": False}, {},
                   {"text": "excited troll mode", "alt": "exit control mode"}):
            a = self.start(wake=True)
            kw = dict(kw)
            self.assertIn("off", self.what(self.say(kw.pop("text", "exit control mode"), **kw)))
            self.assertEqual(self.s.before_step(a.gen), "stop")
            self.say("Hey Jarvis, open control mode", wake=True)
            self.assertTrue(self.s.on)
        self.assertEqual(self.say("exit", pc_sound=True), [])     # a video's line
        self.assertTrue(self.s.on)

    def test_dont_play_never_plays(self):
        self.assertEqual(self.say("don't play it"), [])
        self.assertEqual(self.say("gaana mat chalao"), [])
        self.assertIsNone(self.s.next())
        a = self.start("play Dark on YouTube")
        self.assertIn("cancel", self.what(self.say("don't play Dark")))
        a = self.start()
        self.say("play Dark on YouTube")
        self.assertEqual(self.what(self.say("don't play Dark")), ["box"])
        self.assertEqual((self.s.waiting, self.s.before_step(a.gen)), ([], "go"))

    def test_he_takes_over_then_continues(self):
        a = self.start()
        self.assertEqual(self.what(self.s.touched()), ["box"])
        self.assertEqual(self.s.touched(), [])            # one message, not one a key
        self.assertEqual(self.s.before_step(a.gen), "wait")
        self.say("continue")
        self.assertEqual(self.s.before_step(a.gen), "look")
        self.assertEqual(self.s.before_step(a.gen), "go")

    def test_another_request_while_paused(self):
        a = self.start()
        self.s.touched()
        self.assertEqual(self.what(self.say("open the downloads folder")), ["cancel", "run"])
        b = self.s.next()
        self.assertEqual(b.words, "open the downloads folder")
        self.s.finish(b.gen, self.t)
        self.assertIsNone(self.s.next())
        self.assertEqual(self.s.before_step(a.gen), "stop")
        self.say("continue")
        again = self.s.next()
        self.assertEqual((again.id, self.s.before_step(again.gen)), (a.id, "look"))

    def test_an_answer_only_after_the_question(self):
        self.start()
        self.s.asked("Say \"allowed, allowed\"", at=self.t + 10)
        self.say("allowed allowed", after=1)              # begun before the question
        self.assertIsNotNone(self.s._question)
        out = self.say("allowed, allowed", after=12)
        self.assertEqual((out[0].what, out[0].text), ("answer", "allowed, allowed"))
        self.assertEqual(self.say("allowed, allowed"), [])
        self.s.asked("Which one?", at=self.t)
        self.s.tick(self.t + 40)
        self.assertIsNone(self.s._question)


class WordsTest(Base):
    def test_half_a_sentence_then_the_rest(self):
        self.assertEqual(self.what(self.say("open the")), ["box"])
        self.assertIsNone(self.s.next())
        self.say("downloads folder")
        self.assertEqual(self.s.next().words, "open the downloads folder")

    def test_half_a_sentence_then_silence(self):
        self.say("open the")
        self.assertEqual(self.s.tick(self.t + 3), [])
        self.assertEqual(self.what(self.s.tick(self.t + 8)), ["hide"])
        self.assertIsNone(self.s.next())

    def test_play_alone_waits_a_moment(self):
        self.say("play")
        self.assertIsNone(self.s.next())
        self.say("Kesariya", after=1.5)
        self.assertEqual(self.s.next().words, "play Kesariya")
        self.s.finish(self.s.current.gen, self.t)
        self.say("play")
        self.assertEqual(self.what(self.s.tick(self.t + 2.5)), ["run"])

    def test_half_a_correction(self):
        a = self.start()
        self.say("no, open the")
        self.assertEqual(self.s.before_step(a.gen), "wait")
        self.say("downloads folder")
        b = self.s.next()
        self.assertEqual((b.words, b.about), ("open the downloads folder", a.words))

    def test_hindi_and_hinglish(self):
        self.say("gaana chalao")
        self.assertEqual(self.s.next().words, "gaana chalao")
        self.assertEqual(self.what(self.say("awaaz kam karo")), ["beside"])
        self.assertIn("cancel", self.what(self.say("ruk jao")))
        self.start("weather batao")
        self.assertIn("off", self.what(self.say("exit control mode")))

    def test_two_people_talking(self):
        for t in ("Did you see that match yesterday?", "Yeah it was great.",
                  "We should open a new office.", "I'll play cricket tomorrow.",
                  "What do you want for dinner"):
            if judge(t) is None:
                self.assertEqual(self.say(t), [], t)
        self.assertIsNone(self.s.next())
        self.assertGreater(self.s.ignored, 3)


class OneWakeTest(Base):
    """The default over PC sound: one "Hey Jarvis" per command."""

    def test_the_next_words_need_their_own(self):
        self.assertEqual(self.what(self.say("Hey Jarvis, volume 40", wake=True,
                                            pc_sound=True)), ["run"])
        self.assertEqual(self.say("open the downloads folder", pc_sound=True), [])
        self.assertEqual(self.s.tick(self.t + 60), [])
        self.assertEqual(len(self.s.waiting), 1)

    def test_wants_says_what_hear_would_do_and_changes_nothing(self):
        self.start("play Dark on YouTube")
        for t in ("open the downloads folder", "so he told me", "stop", "don't play Dark",
                  "No, the other one.", "No, I don't think so.", "open the", "the", "hold on",
                  "exit control mode", "don't play that song they like", "volume 40"):
            for sound in (False, True):
                h = cm.Heard(t, self.t + 3, self.t + 4, alt=t, pc_sound=sound)
                n = self.s.ignored
                wants = self.s.wants(h)
                self.assertEqual((self.s.ignored, len(self.s.waiting), self.s._half),
                                 (n, 0, None))
                other = cm.Session(judge, self.s.unfinished)
                other.hear(cm.Heard("open control mode", 0, 1, wake=True))
                other.hear(cm.Heard("play Dark on YouTube", self.t, self.t + 1))
                other.next()
                self.assertEqual(bool(other.hear(h)), wants, (t, sound))

    def test_nothing_starts_while_a_question_waits(self):
        a = self.start()
        self.say("open the downloads folder")
        self.s.asked("Which one?", at=self.t)
        self.s.finish(a.gen, self.t)
        self.assertIsNone(self.s.next())
        self.assertEqual(self.what(self.say("the second one")), ["answer", "run"])
        b = self.s.next()
        self.assertEqual((b.words, b.answer), ("the second one", True))
        self.s.asked("Which one?", at=self.t)
        self.s.finish(b.gen, self.t)
        self.assertEqual(self.what(self.s.tick(self.t + 40)), ["no_answer", "run"])
        self.assertEqual(self.s.next().words, "open the downloads folder")


class SoundTest(Base):
    cfg = {"run_s": 8.0}

    def test_a_video_talking(self):
        self.assertEqual(self.say("open the downloads folder", pc_sound=True), [])
        self.assertEqual(self.say("volume 100", own=False), [])
        out = self.say("Hey Jarvis, volume 40", wake=True, pc_sound=True)
        self.assertEqual(self.what(out), ["sound_low", "run"])
        self.assertEqual(self.what(self.say("open the downloads folder", after=5,
                                            pc_sound=True)), ["run"])      # in the run
        self.assertEqual(self.say("volume 100", after=2, pc_sound=True, own=False), [])
        self.assertEqual(self.say("so he told me", after=2, pc_sound=True), [])
        self.assertEqual(self.s.tick(self.t + 1), [])
        self.assertEqual(self.what(self.s.tick(self.t + 9)), ["sound_back"])
        n = len(self.s.waiting)
        self.assertEqual(self.say("volume 100", after=9, pc_sound=True), [])
        self.assertEqual(len(self.s.waiting), n)

    def test_talk_doesnt_keep_the_run_open(self):
        self.say("Hey Jarvis, volume 40", wake=True, pc_sound=True)
        until = self.s._run_until
        self.say("so he told me", pc_sound=True)
        self.assertEqual(self.s._run_until, until)

    def test_a_call_a_game_and_dictation(self):
        for where in ("call", "game", "dictating"):
            self.assertEqual(self.say("volume 40", elsewhere=where), [])
            self.assertEqual(self.what(self.say("Hey Jarvis, volume 40", elsewhere=where,
                                                wake=True)), ["run"])
            self.assertEqual(self.say("volume 50", elsewhere=where), [])


class LiveTest(Base):
    def test_a_simple_one_starts_before_he_has_finished_once(self):
        out = self.say("volume 40", uid=70, final=False)
        self.assertEqual(self.what(out), ["beside"])
        self.assertEqual(self.say("volume 40", uid=70, final=False), [])
        self.s.did(out[0].gen, "volume 40", undo="back")
        self.s.finish(out[0].gen, self.t)
        self.assertEqual(self.say("Volume 40.", uid=70), [])
        self.assertIsNone(self.s.next())

    def test_the_final_words_differ(self):
        out = self.say("volume 40", uid=70, final=False)
        self.s.did(out[0].gen, "volume 40", undo="back")
        out = self.say("volume 45", uid=70)
        self.assertEqual(self.what(out), ["cancel", "undo", "run"])
        out = self.say("volume 20", uid=71, final=False)     # something waits: no early start
        self.assertEqual(out, [])

    def test_the_final_words_never_come(self):
        out = self.say("volume 40", uid=70, final=False)
        self.s.did(out[0].gen, "volume 40", undo="back")
        self.assertEqual(self.what(self.s.tick(self.t + 10)), ["cancel", "undo"])

    def test_what_never_starts_early(self):
        for k, (t, alt) in enumerate((
                ("open the downloads folder", None), ("volume 40", "volume 14"),
                ("volume 40", ""), ("don't pause the video", None), ("play", None),
                ("wait pause the video", None), ("open spotify", None))):
            self.assertEqual(self.say(t, alt=alt, uid=200 + k, final=False), [], t)


class Sock:
    def __init__(self, net):
        self.net, self.got, self.closed = net, [], False

    def send(self, b):
        if self.net["down"]:
            raise OSError
        self.got.append(b[0])

    def commit(self):
        if self.net["down"]:
            raise OSError
        out, self.got = self.got, []
        return " ".join(map(str, out))

    def close(self):
        self.closed = True


class HearingTest(unittest.TestCase):
    def setUp(self):
        self.net, self.socks = {"down": False}, []
        self.meter = cm.Meter({})
        self.h = cm.Hearing(self.connect, self.meter, rate=100)

    def connect(self):
        self.socks.append(Sock(self.net))
        return self.socks[-1]

    def speak(self, words, t, cloud=True):
        for k, w in enumerate(words):
            self.h.speech([w] * 100, t + k, cloud)        # one second each

    def test_the_connection_is_renewed_without_losing_a_word(self):
        self.speak([1, 2], 0)
        self.assertEqual(self.h.end(2), "1 2")
        self.h.forget(2)
        self.speak([3], 700)
        self.assertEqual(self.h.end(701), "3")
        self.h.forget(701)                                # old: closed in the silence
        self.assertTrue(self.socks[0].closed)
        self.speak([4], 710)
        self.assertEqual((self.h.end(711), len(self.socks)), ("4", 2))
        self.h.forget(711)
        self.speak([5, 6], 1549)                          # too old in mid sentence
        self.assertEqual((self.h.end(1551), len(self.socks)), ("5 6", 3))

    def test_the_network_goes_away_and_comes_back(self):
        self.speak([1], 0)
        self.net["down"] = True
        self.speak([2, 3], 1)
        self.assertIsNone(self.h.end(3))
        self.assertEqual([b[0] for b in self.h.audio()], [1, 2, 3])   # all of it, for local
        self.h.forget(3)
        self.speak([4], 5)
        self.assertIsNone(self.h.end(6))
        self.assertEqual(len(self.socks), 1)              # not tried again yet
        self.h.forget(6)
        self.net["down"] = False
        self.speak([5], 40)
        self.assertEqual(self.h.end(41), "5")

    def test_sound_kept_on_the_pc_until_it_looks_like_a_request(self):
        self.speak([1, 2], 0, cloud=False)
        self.assertEqual((self.socks, self.meter.seconds), ([], 0))
        self.speak([3], 2)
        self.assertEqual(self.h.end(3), "1 2 3")

    def test_the_money_cap(self):
        self.meter.seconds = 1799.5                       # 0.15 dollars at 0.30 an hour
        self.speak([1, 2, 3], 0)
        self.assertIsNone(self.h.end(3))                  # over it: heard locally
        self.h.forget(3)
        self.speak([4], 4)
        self.assertIsNone(self.h.end(5))
        self.assertLess(self.meter.usd, 0.151)
        spent = cm.Hearing(self.connect, cm.Meter({}, today_usd=lambda: 0.31), rate=100)
        n = len(self.socks)
        spent.speech([1] * 100, 0)
        self.assertEqual(len(self.socks), n)

    def test_a_tv_for_hours_is_not_kept(self):
        self.speak(range(500), 0)
        self.assertEqual(len(self.h.audio()), 30)


class IdleTest(Base):
    def size(self):
        s = self.s
        return sum(sys.getsizeof(x) for x in (s.waiting, s.beside, s._seen)) + \
            len(s.waiting) + len(s.beside)

    def test_two_hours_idle(self):
        meter, socks = cm.Meter({}), []
        hearing = cm.Hearing(lambda: socks.append(1), meter)
        for k in range(200):                              # talk that is not for Jarvis
            self.say("so he told me about it")
        before = self.size()
        for k in range(7200):
            self.t += 1
            self.assertEqual(self.s.tick(self.t), [])
            hearing.idle()
            if k % 10 == 0:
                self.say("so he told me about it", after=0)
        self.assertEqual((self.size(), meter.usd, socks), (before, 0.0, []))
        self.assertTrue(self.s.on)
        self.assertEqual(self.what(self.say("volume 40")), ["run"])


class TakenBackTest(unittest.TestCase):
    """While an order runs, a no about it ends it at once, whatever he says before the no."""

    RUNS = "message asha hi, allowed"
    STOPS = (
        "hold on, don't", "oh wait don't", "on second thought don't send it", 'no wait, not to Asha',
        'hmm, leave it', 'arre ruk, mat bhej', 'rehne de yaar', 'oops, not Asha',
        "please please don't send that", "you know what, don't message her", 'sorry, wrong person',
        'nahi nahi mat bhejna', 'bhai mat bhej usko', 'actually forget it', 'um never mind that',
        "hang on, don't send it yet", "okay no, don't do that", "listen, I don't want to send that",
        'chhod do usko', 'abhi mat bhejo', 'wait, Riya not Asha', "I changed my mind, don't send",
        'yaar nahi bhejna hai woh', "eh, on reflection don't", "one second, that's not right",
        "that isn't right", "oh no that's Riya's message, not his", "I didn't mean that",
        "don't you dare send that", 'bas karo', 'please stop that', 'bhai ruko ruko', "no no don't",
        'nahi Riya ko', 'not that one', 'scratch that', "undo that, don't send", 'sorry Riya', 'actually Riya',
        'galat bheja, rehne do', 'it should be Riya not her', 'hold it', 'wait wait wait', "don't do anything",
    )
    GOES_ON = (
        'volume 20 kar', 'and open notepad', "then don't let me forget the milk, remind me at five",
        'what is 15 percent of 3400', 'after that play some music', 'show me the news', 'mute',
        'next open spotify', "also tell Riya I'm not free", 'how do I stop hiccups',
        "play don't stop believing", "what's not working in my code", 'close the calculator',
        "tell Riya I'm not coming", "Riya ko bolo mat aana", "search for never gonna give you up", "stop the music",
        "wait, what time is it", "I don't think so, mummy", "open notepad, don't close Word", "she can't come today")

    def running(self):
        s = cm.Session(judge, lambda t: turn.extra(t, DANGLING) > 0)
        s.gate = lambda text: True
        s.hear(cm.Heard("open control mode", 0.0, 0.1, wake=True, uid=1))
        s.hear(cm.Heard(self.RUNS, 1.0, 2.0, uid=2))
        return s, s.next()

    def test_it_ends(self):
        for words in self.STOPS:
            s, t = self.running()
            h = cm.Heard(words, 3.0, 4.0, uid=3)
            self.assertTrue(s.wants(h), words)
            out = s.hear(h)
            self.assertIn(("cancel", t.gen), [(d.what, d.gen) for d in out], words)
            self.assertFalse(s.alive(t.gen), words)

    def test_it_goes_on(self):
        for words in self.GOES_ON:
            s, t = self.running()
            s.hear(cm.Heard(words, 3.0, 4.0, uid=3))
            self.assertTrue(s.alive(t.gen), words)

    def test_the_one_that_waits(self):
        s, t = self.running()
        s.hear(cm.Heard("message riya good night", 3.0, 4.0, uid=3))
        out = s.hear(cm.Heard("wait, don't message riya good night", 5.0, 6.0, uid=4))
        self.assertEqual([(d.what, d.text) for d in out], [("box", "Dropped: message riya good night")])
        self.assertTrue(s.alive(t.gen))


if __name__ == "__main__":
    unittest.main()
