"""2026-11-17 evening: a show's dialogue and Spotify's own music woke Jarvis (13 pauses in
5 minutes; a random YouTube video; Spotify started by "action here"). Tests for the PC
sound check, the voice floor while sound plays, the "words must ask for it" rule, and
learning only from wakes that were surely the owner."""
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import brain, listener, wakelearn
from jarvis.loopback import STEP_S, EchoJudge


class FakeLoop:
    def __init__(self, steps):
        self.ok = True
        self._steps = steps

    def steps(self, since):
        return {n: [s for s in st if s[0] >= since] for n, st in self._steps.items()}


def scene(seconds=50.0, gain=0.3, voice_at_end=0.0, speakers=True, seed=0):
    """Speakers playing a video; the mic hears gain x it plus a little room noise, and
    in the last 1.2 s maybe a voice on top (voice_at_end x what the speakers add)."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, STEP_S)
    loop_e = rng.uniform(1e-4, 1e-3, len(t)) if speakers else np.zeros(len(t))
    mic_e = gain * loop_e + 2e-7
    last = t > seconds - 1.2
    mic_e[last] += voice_at_end * gain * loop_e[last].mean() + (
        voice_at_end * 1e-4 if not speakers else 0)
    judge = EchoJudge(FakeLoop({"Speakers (iFi)": list(zip(t, loop_e)),
                                "Headphones (Sound Slick IV)": list(zip(t, np.zeros(len(t))))}))
    judge._mic = deque(zip(t, mic_e))
    return judge, float(t[-1])


class EchoJudgeTest(unittest.TestCase):
    def test_the_video_alone_is_echo(self):
        for seed in range(5):
            judge, now = scene(seed=seed)
            verdict, excess = judge.judge(now)
            self.assertEqual(verdict, "echo", (seed, excess))

    def test_a_voice_over_the_video_is_a_voice(self):
        judge, now = scene(voice_at_end=3.0)        # the owner ~5 dB over the video
        self.assertEqual(judge.judge(now)[0], "voice")

    def test_silent_pc_means_the_sound_came_from_the_room(self):
        judge, now = scene(speakers=False, voice_at_end=5.0)
        self.assertEqual(judge.judge(now)[0], "voice")

    def test_just_started_playing_is_unknown(self):
        judge, now = scene(seconds=5.0)
        self.assertEqual(judge.judge(now)[0], "unknown")

    def test_no_capture_is_unknown(self):
        judge, now = scene()
        judge.loop.ok = False
        self.assertEqual(judge.judge(now)[0], "unknown")


class ListenerSoundCheckTest(unittest.TestCase):
    def listener(self, verdict, playing, voice=0.5, stock=0.05, mine=0.99, room=None):
        lis = listener.Listener.__new__(listener.Listener)
        lis.state = "idle"
        lis._ring = deque(maxlen=30)
        lis._stock_recent = deque(maxlen=6)
        lis.wake = mock.Mock()
        lis.wake.predict.return_value = {"hey_jarvis": stock}
        lis.wake_name = "hey_jarvis"
        lis.threshold = 0.3
        lis.personal = SimpleNamespace(score=lambda x: mine, threshold=0.9, gate=0.03,
                                       play_gate=0.03, last=None)
        lis._check_model_file = lambda now: None
        lis._last_wake = 0.0
        lis._mic_hint_at = float("-inf")   # never shown (0.0 is "recent" on a machine up < 120 s)
        lis.overlay = mock.Mock()
        from jarvis.voiceid import VoiceID
        v = VoiceID.__new__(VoiceID)
        v.cfg = {"enabled": False, "strong_wake": 0.75, "floor_while_playing": 0.6}
        v.wake_ref = v.cmd_ref = object()
        v.threshold, v.wake_floor = 0.63, 0.42
        v.score_wake = lambda audio: voice
        lis.voice = v
        lis.echo = SimpleNamespace(judge=lambda: (verdict, 1.0), mic_step=lambda x: None,
                                   room_check=lambda: room)
        lis.learner = None
        lis.pc_sound = SimpleNamespace(playing=lambda: playing, media_playing=lambda: False,
                                       mic_taken=lambda: None)
        lis._begin = mock.Mock()
        lis._app = None
        return lis

    def woke(self, **kw):
        lis = self.listener(**kw)
        lis._idle_step(np.zeros(1280, np.float32))
        return lis._begin.called, lis

    def checked_only(self, **kw):
        """Never acted on unchecked: no wake, or one that needs the wake clip's check to
        say "Jarvis" (2026-11-18 ~18:30: loud music hides him from these raw-mic checks
        while his model on the cleaned mic is sure; then Whisper decides, and no answer
        in time is a no)."""
        ok, lis = self.woke(**kw)
        return not ok or bool(lis._wake_meta.get("needs_yes") and lis._wake_meta["unsure"])

    def test_the_pcs_own_sound_never_wakes(self):
        self.assertTrue(self.checked_only(verdict="echo", playing=True, voice=0.9))
        self.assertFalse(self.woke(verdict="echo", playing=False, voice=0.9)[0])
        # Under his trigger, as before: nothing at all.
        self.assertFalse(self.woke(verdict="echo", playing=True, voice=0.9, mine=0.8)[0])

    def test_voice_floor_while_playing_unless_a_real_voice_was_heard(self):
        self.assertTrue(self.checked_only(verdict="unknown", playing=True, voice=0.5))
        self.assertFalse(self.woke(verdict="unknown", playing=True, voice=0.5, mine=0.8)[0])
        self.assertTrue(self.woke(verdict="unknown", playing=True, voice=0.7)[0])
        self.assertTrue(self.woke(verdict="voice", playing=True, voice=0.5)[0])

    def test_wake_details_are_kept_for_the_app(self):
        ok, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.1)
        self.assertTrue(ok)
        self.assertEqual(lis._wake_meta["echo"], "voice")
        self.assertTrue(lis._wake_meta["strong"])
        _, lis = self.woke(verdict="voice", playing=False, voice=0.5, stock=0.1)
        self.assertFalse(lis._wake_meta["strong"])


def env_scene(voice_db=None, pc_db=0.0, seconds=8.0, lag=0.12, seed=0, pc_on=True):
    """Made-up 20 ms envelopes (log10 power): the PC plays speech-like loudness; the mic
    hears it `lag` s later, pc_db higher, over a floor; optionally a voice in the last
    second, voice_db over the PC's sound at the mic."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 0.02)
    syll = np.convolve(rng.random(len(t)) > 0.8, np.ones(8), "same")
    pc = np.where(syll > 0, 3.0 + rng.normal(0, 0.4, len(t)), -9.0) if pc_on else \
        np.full(len(t), -9.0)
    mic_pc = np.interp(t - lag, t, pc, left=-9.0) + pc_db
    mic = np.maximum(mic_pc, -2.0) + rng.normal(0, 0.05, len(t))
    if voice_db is not None:
        last = t > seconds - 0.9
        mic[last] = np.maximum(mic[last], np.percentile(mic_pc[mic_pc > 0], 50) + voice_db / 10)
    return (t, mic), {"Headphones": (t, pc)}, float(t[-1])


class FrameByFrameTest(unittest.TestCase):
    """loopback.above_pc / EchoJudge.room_check (design note: the video woke
    Jarvis, his shouted "Hey Jarvis" over it was dropped)."""

    def test_only_the_pc_nothing_above(self):
        from jarvis.loopback import above_pc
        mic, outs, now = env_scene()
        got = above_pc(mic, outs, now)
        self.assertLessEqual(got["above"], 1)
        self.assertGreater(got["r"], 0.8)
        self.assertAlmostEqual(got["lag_ms"], 120, delta=20)

    def test_a_voice_over_it(self):
        from jarvis.loopback import above_pc
        mic, outs, now = env_scene(voice_db=15)
        self.assertGreaterEqual(above_pc(mic, outs, now)["above"], 5)

    def test_cant_tell(self):
        from jarvis.loopback import above_pc
        mic, outs, now = env_scene()
        self.assertIsNone(above_pc(mic, {}, now))
        self.assertIsNone(above_pc((mic[0][-20:], mic[1][-20:]), outs, now))
        _, silent, _ = env_scene(pc_on=False)
        self.assertIsNone(above_pc(mic, silent, now))

    def judge(self, scene, voice_level):
        mic, outs, now = scene
        j = EchoJudge(SimpleNamespace(ok=True, envelopes=lambda since: outs))
        j._mic_env = SimpleNamespace(series=lambda since: mic)
        with mock.patch.object(EchoJudge, "_voice_level", voice_level):
            return j.room_check(now)

    def test_verdicts(self):
        # Headphones leaking: the PC's sound at the mic is far under his voice.
        self.assertEqual(self.judge(env_scene(), 6.0)["verdict"], "pc")
        self.assertEqual(self.judge(env_scene(voice_db=15), 6.0)["verdict"], "voice")
        # Speakers as loud as he is: no frame above, but it can't say it was only the PC.
        self.assertEqual(self.judge(env_scene(), 3.2)["verdict"], "unsure")
        # Without his clips there's no level to compare with: never "pc".
        self.assertEqual(self.judge(env_scene(), float("nan"))["verdict"], "unsure")

    def test_envelope_frames_and_times(self):
        from jarvis.loopback import Envelope
        e = Envelope(48000)
        e.add(np.zeros(48000 // 2, np.float32), 10.0)          # 0.5 s of silence
        e.add(np.ones(960 + 100, np.float32) * 0.1, 10.022)
        t, v = e.series(0)
        self.assertEqual(len(t), 26)
        self.assertAlmostEqual(t[-1], 10.022 - 100 / 48000, places=6)
        self.assertLess(v[0], -8)
        self.assertGreater(v[-1], v[0] + 3)


class ListenerFrameCheckTest(ListenerSoundCheckTest):
    """The listener with the frame-by-frame verdict (fake), while a video plays."""

    def test_the_videos_own_voice_is_ignored(self):
        pc = {"verdict": "pc", "above": 0, "r": 0.9, "lag_ms": 100, "pc_level": 2.0,
              "voice_level": 6.0, "device": "Headphones"}
        # 22:17-22:19: personal model 0.92-1.0, stock 0.03-0.04, "voice 8-10x" before.
        # Since 2026-11-18 ~18:30 (echo cancelling cleans the mic his model hears) it
        # waits for the wake clip's check to hear "Jarvis"; no yes, nothing runs.
        self.assertTrue(self.checked_only(verdict="voice", playing=True, voice=0.6,
                                          stock=0.04, room=pc))
        self.assertFalse(self.woke(verdict="voice", playing=True, voice=0.6, stock=0.04,
                                   room=pc, mine=0.8)[0])
        # The stock model is rarely set off by a video: its wakes aren't dropped here.
        self.assertTrue(self.woke(verdict="voice", playing=True, voice=0.7, stock=0.4,
                                  mine=0.1, room=pc)[0])

    def test_his_shout_over_the_video_gets_through(self):
        voice = {"verdict": "voice", "above": 12, "r": 0.5, "lag_ms": 100,
                 "pc_level": 2.0, "voice_level": 6.0, "device": "Headphones"}
        # 21:58-21:59: stock 0.33-0.42, voice 0.2-0.44 -> "from another voice".
        for verdict in ("unknown", "voice", "echo"):
            self.assertTrue(self.woke(verdict=verdict, playing=True, voice=0.3, stock=0.38,
                                      mine=0.1, room=voice)[0], verdict)
        self.assertFalse(self.woke(verdict="unknown", playing=True, voice=0.3, stock=0.38,
                                   mine=0.1, room=None)[0])          # as before


class UnsureWakeTest(ListenerSoundCheckTest):
    """22:50-22:51: talk set the personal model off (0.96-1.0) with stock 0.03."""

    def test_personal_only_with_a_still_stock_model_is_unsure(self):
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.03)
        self.assertTrue(lis._wake_meta["unsure"])
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.15)
        self.assertFalse(lis._wake_meta["unsure"])
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.6, mine=0.1)
        self.assertFalse(lis._wake_meta["unsure"])                 # the stock model's own
        # Under 0.5 with his model saying no: "soft" since 2026-11-18 11:21 (talk woke it
        # at stock 0.31, his model 0.006), checked like an unsure wake.
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.4, mine=0.1)
        self.assertTrue(lis._wake_meta["unsure"] and lis._wake_meta["soft"])
        self.assertTrue(lis._soft)

    def test_no_live_words_while_unsure(self):
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.03)
        lis._no_box = False
        lis._audio = []
        lis.vad = SimpleNamespace(accept_waveform=lambda x: None, is_speech_detected=lambda: True,
                                  empty=lambda: True)
        lis.online = SimpleNamespace(is_ready=lambda s: False, get_result=lambda s: "so then he")
        lis._stream = SimpleNamespace(accept_waveform=lambda r, x: None)
        lis._partial, lis._speech_at, lis._quiet_since = "", None, None
        lis._t0 = 1e18                                            # never times out here
        lis.stop_word = "terminate"
        lis.stt = {"no_speech_timeout": 5, "max_command": 15}
        lis._follow = False
        lis._listen_step(np.zeros(1280, np.float32), app=None)
        lis.overlay.partial.assert_not_called()
        lis._unsure, lis._partial = False, ""                    # a sure wake: words show
        lis._listen_step(np.zeros(1280, np.float32), app=None)
        lis.overlay.partial.assert_called_once_with("so then he")

    def test_dictation_starting_while_listening_drops_it(self):
        """23:20:52: a wake, then Wispr Flow two seconds later; the dictation became a
        command and the video stayed down 23 s."""
        _, lis = self.woke(verdict="voice", playing=False, voice=0.7, stock=0.4)
        lis.state, lis._audio, lis._follow, lis._partial = "listening", [], False, "just"
        lis._ring = deque()
        lis.pc_sound.mic_taken = lambda: "Wispr Flow"
        ended = []
        app = SimpleNamespace(wake_ended=lambda said_nothing: ended.append(said_nothing))
        lis._listen_step(np.zeros(1280, np.float32), app=app)
        self.assertEqual(lis.state, "idle")
        self.assertEqual(ended, [False])                 # sound back up, nothing paused
        self.assertEqual(lis._audio, [])
        lis.overlay.hide.assert_called()


class LearnOnlySureWakesTest(unittest.TestCase):
    def test_unsure_wake_that_ran_an_action_isnt_learnt(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            L = wakelearn.LiveLearner(Path(d), clock=lambda: 1000.0)
            L.observe(np.ones(wakelearn.DIM), 0.5, 0.0, 0.0, 0.9)
            L.woke(strong=False)
            L.outcome("pos")
            self.assertEqual(L._pos, [])
            L.woke(strong=True)
            L.outcome("pos")
            self.assertEqual(len(L._pos), 1)


class WordsMustAskForItTest(unittest.TestCase):
    """Every false wake that acted on 2026-11-17, and the real commands around them."""
    CTX = ("Right now: Paused: Spotify (Don Toliver - You). YouTube videos open in Brave "
           "(* = the tab on screen): SIDEMEN FIRST TO ESCAPE THE MANSION")

    def test_false_wakes_do_nothing(self):
        for said, tool, args in (
                ("action here.", "media", {"action": "play", "app": "spotify"}),
                ("DNF please.", "app_control", {"app": "youtube", "action": "previous"}),
                ("He joined us.", "youtube_play", {"query": "SIDEMEN FIRST TO ESCAPE THE MANSION"}),
                ("Let's try another one. Could Sarah's plan B really have been this painless?",
                 "youtube_play", {"query": "Sarah's plan B painless"})):
            self.assertEqual(brain.sanity_check(said, tool, args, self.CTX), ("ignore", {}),
                             said)

    def test_real_commands_still_act(self):
        for said, tool, args, alt in (
                ("Layer Netflix.", "media", {"action": "play", "app": "netflix"}, None),
                ("Please fortify.", "media", {"action": "play", "app": "spotify"}, None),
                ("Plain access.", "media", {"action": "play", "app": "netflix"}, "Play Net"),
                ("Full screen the YouTube video.", "app_control",
                 {"app": "youtube", "action": "full_screen"}, None),
                ("that sidemen thing, the mansion one", "youtube_play",
                 {"query": "SIDEMEN FIRST TO ESCAPE THE MANSION"}, None),
                ("is it gonna rain today", "web_search", {"query": "rain today"}, None)):
            got = brain.sanity_check(said, tool, dict(args), self.CTX, alt=alt)
            self.assertEqual(got[0], tool, said)
        # Changed 2026-11-18 (owner via the coordinator): reminders aren't built, so
        # Jarvis says so instead of saving one as a fact that never fires.
        # Changed 2026-11-19 (owner: "It should be able to now that I have linked
        # everything"): a reminder is a task through the Guardian; timers / alarms
        # still can't.
        self.assertEqual(brain.sanity_check("remind me to call mom at 5", "remember",
                                            {"text": "call mom at 5"}, self.CTX),
                         ("add_task", {"title": "Call mom", "when": "at 5"}))
        self.assertEqual(brain.sanity_check("set a timer for 5 minutes", "app_control",
                                            {"app": "other", "action": "timer"}, self.CTX),
                         ("answer", {"text": brain.CANT_REMIND}))

    def test_answers_to_jarvis_questions_are_exempt(self):
        self.assertEqual(brain.sanity_check("the mansion one", "youtube_play",
                                            {"query": "SIDEMEN FIRST TO ESCAPE THE MANSION"},
                                            self.CTX, answering=True)[0], "youtube_play")


class SecondHearingReachesTheModelTest(unittest.TestCase):
    def test_alt_in_prompt_and_answering_flag(self):
        b = brain.Brain.__new__(brain.Brain)
        seen = {}

        def ask(prompt, text, **kw):
            seen.update(prompt=prompt, **kw)
            return "ignore", {}
        b._ask_model = ask
        b.decide("Plain access.", None, context=None, alt="Play Net", answering=False)
        # 2026-11-18: both hearings as a numbered pair of equals (the wording the
        # hearing probe tested), not "(A second speech recogniser heard: ...)".
        self.assertIn('two speech-to-text passes', seen["prompt"])
        self.assertIn('1. "Plain access."\n2. "Play Net"', seen["prompt"])
        self.assertEqual(seen["second"], "Play Net")
        self.assertEqual(seen["alt"], "Play Net")
        b.decide("Play Netflix.", None, alt="play netflix")      # same words: not repeated
        self.assertNotIn("second speech", seen["prompt"])



class GateFloorTest(unittest.TestCase):
    def test_retraining_cant_loosen_the_stock_gate_below_the_floor(self):
        lis = listener.Listener.__new__(listener.Listener)
        lis.cfg = {"wake": {}}
        p = SimpleNamespace(gate=0.02, play_gate=0.005)
        lis._floor_gates(p)
        self.assertEqual((p.gate, p.play_gate), (0.03, 0.03))
        p = SimpleNamespace(gate=0.05, play_gate=0.04)
        lis._floor_gates(p)
        self.assertEqual((p.gate, p.play_gate), (0.05, 0.04))



class ReviewFixesTest(unittest.TestCase):
    """Bugs found in the 2026-11-17 evening code review."""
    CTX = ("Right now: Paused: Spotify (Don Toliver - You). In front: Brave, Netflix. "
           "YouTube videos open in Brave (* = the tab on screen): * Impractical Jokers: "
           "YouTuber Edition (Ft. KSI) | I Solved Every Board Game | What Happens Next")
    ASKED = ('\nEarlier the user said: "Layer Netflix.". You asked: "Which one would you '
             'like to watch?". The request below is their answer; combine both and act.')

    def test_a_tv_line_is_not_an_answer(self):
        # 18:16:43 live: "He joined us." after Jarvis's question played a video.
        S = brain.sanity_check
        ctx = self.CTX + self.ASKED
        for tool, args in (("youtube_play", {"query": "Impractical Jokers: YouTuber Edition (Ft. KSI)"}),
                           ("video", {"query": "", "vague": True}),
                           ("media", {"action": "play", "app": "youtube"})):
            self.assertEqual(S("He joined us.", tool, args, ctx, answering=True),
                             ("ignore", {}), tool)

    def test_real_answers_still_work(self):
        S = brain.sanity_check
        ctx = self.CTX + self.ASKED
        self.assertEqual(S("Stranger Things", "netflix_open", {"title": "Stranger Things"},
                           ctx, answering=True)[0], "netflix_open")
        self.assertEqual(S("the board game one", "youtube_play",
                           {"query": "I Solved Every Board Game"}, ctx, answering=True)[0],
                         "youtube_play")
        q = ('\nEarlier the user said: "open it". You asked: "Would you like me to open '
             'WhatsApp?". The request below is their answer; combine both and act.')
        self.assertEqual(S("Yes.", "whatsapp_open", {}, self.CTX + q, answering=True)[0],
                         "whatsapp_open")

    def test_ordinary_talk_doesnt_count_as_asking(self):
        for said, tool in (("What are you doing?", "youtube_play"),
                           ("Look at the screen", "video"),
                           ("I don't know about it", "media"),
                           ("the last time I saw him", "media"),
                           ("I like that", "app_control"),
                           ("this is by far the best", "spotify_play"),
                           ("what's new with you", "youtube_play"),
                           ("the show was so good", "youtube_play")):
            self.assertFalse(brain.has_evidence(tool, said, self.CTX), said)

    def test_naming_an_open_video_still_counts(self):
        self.assertTrue(brain.has_evidence("video", "that impractical thing", self.CTX))
        self.assertTrue(brain.has_evidence("youtube_play", "the board game one", self.CTX))

    def test_both_wake_models_are_reset_after_a_command(self):
        lis = listener.Listener.__new__(listener.Listener)
        lis.wake, lis.personal = mock.Mock(), mock.Mock()
        lis._reset_wake()
        lis.wake.reset.assert_called_once()
        lis.personal.reset.assert_called_once()
        self.assertGreater(lis._observe_after, 0)

    def test_an_old_question_is_dropped(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.cfg = {"overlay": {"hold_ms": 0}}
        a._pending = {"request": "play netflix", "question": "Which show?", "rounds": 1,
                      "at": app_mod.time.monotonic() - 3600}
        a._duck = None
        a._cancel = mock.Mock()
        seen = {}
        a._decide_and_act = lambda text, hold, pending, entry, meta: seen.update(p=pending)
        a._log_command = mock.Mock()
        a._learn = mock.Mock()
        a._handle("play the cricket highlights", {})
        self.assertIsNone(seen["p"])


if __name__ == "__main__":
    unittest.main()
