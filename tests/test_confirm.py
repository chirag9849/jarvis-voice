"""jarvis.confirm: was a command right? Strict labels from evidence, modelled on his real
log (2026-11-17). Made-up rows and log lines only: no files, no network, no Claude."""
import unittest
from datetime import datetime, timedelta

from jarvis import confirm

T0 = datetime(2026, 11, 17, 21, 0, 0)
SURE = {"stock": 0.41, "personal": 0.9, "voice": 0.7, "echo": "voice"}
UNSURE = {"stock": 0.03, "personal": 0.97, "voice": 0.7, "echo": "voice"}


def at(sec: float) -> str:
    return (T0 + timedelta(seconds=sec)).strftime("%Y-%m-%d %H:%M:%S")


def ts(sec: float) -> float:
    return (T0 + timedelta(seconds=sec)).timestamp()


def row(sec, heard, tool, args=None, outcome="done", heard_2=None, wake=SURE, **kw):
    r = {"t": at(sec), "heard": heard, "answering": None, "tool": tool, "args": args or {},
         "source": "model", "brain": "claude", "outcome": outcome}
    if heard_2 is not None:
        r["heard_2"] = heard_2
    if wake is not None:
        r["wake"] = wake
    r.update(kw)
    return r


def facts(sec, heard, tool, local=None, claude=None, ok=(), bad=()):
    return confirm.LogFacts(t=ts(sec + 1.5), heard=heard, tool=tool, source="model",
                            local=[local] if local else [], claude=[claude] if claude else [],
                            ok=list(ok), bad=list(bad))


PAUSE = {"tool": "media", "args": {"action": "pause", "app": "youtube"}}


def label_one(rows, i=0, f=None, now=None, voice=None):
    return confirm.label(rows[i], rows[i + 1:], f, voice, now)


class WordsTest(unittest.TestCase):
    def test_request_key(self):
        k = confirm.request_key
        self.assertEqual(k("Transfer my video that I am playing on my second monitor."),
                         k("transfer my video that I'm playing on my second monitor"))
        self.assertEqual(k("Hey Jarvis, play Netflix."), k("Play Netflix"))
        self.assertEqual(k("Open ThinkSchool"), k("open think school"))
        self.assertEqual(k("Uh, pause the video"), k("pause the video"))
        self.assertNotEqual(k("monitor to"), k("monitor 2"))
        self.assertEqual(k("..."), "")

    def test_two_requests_in_one(self):
        self.assertTrue(confirm.asks_twice("exit full screen and play the second video"))
        self.assertTrue(confirm.asks_twice("Open a new tab, then open Think School"))
        self.assertFalse(confirm.asks_twice("Play the video I was watching"))
        self.assertFalse(confirm.asks_twice("Play Rick and Morty"))   # "and" in a name


class SameActionTest(unittest.TestCase):
    def test_pause_without_an_app_is_pausing_what_plays(self):
        self.assertTrue(confirm.same_action("media", {"action": "pause"},
                                            "media", {"action": "pause", "app": "youtube"}))
        self.assertTrue(confirm.same_action("media", {"action": "pause", "app": "video"},
                                            "media", {"action": "pause", "app": "youtube"}))

    def test_play_needs_the_same_app(self):
        self.assertFalse(confirm.same_action("media", {"action": "play"},
                                             "media", {"action": "play", "app": "netflix"}))
        self.assertFalse(confirm.same_action("media", {"action": "pause", "app": "spotify"},
                                             "media", {"action": "pause", "app": "youtube"}))

    def test_names_by_spelling(self):
        self.assertTrue(confirm.same_action("youtube_play", {"query": "ThinkSchool"},
                                            "youtube_play", {"query": "Think School"}))
        self.assertFalse(confirm.same_action("spotify_play", {"query": "You by Dalton Oliver"},
                                             "spotify_play", {"query": "You by Don Tolliver"}))

    def test_free_text_is_never_the_same(self):
        self.assertFalse(confirm.same_action("answer", {"text": "a"}, "answer", {"text": "a"}))

    def test_window_monitor_matters(self):
        self.assertFalse(confirm.same_action("window", {"action": "move", "monitor": 1},
                                             "window", {"action": "move", "monitor": 2}))

    def test_category(self):
        self.assertEqual(confirm.category("media", {"action": "pause"}), "media.pause")
        self.assertEqual(confirm.category("app_control", {"action": "full_screen"}),
                         "app_control.full_screen")
        self.assertEqual(confirm.category("spotify_play", {"query": "x"}), "spotify_play")


class ConfirmedTest(unittest.TestCase):
    def test_pause_with_every_signal(self):
        rows = [row(0, "Pause the video.", "media", PAUSE["args"], heard_2="Pause the video.")]
        f = facts(0, "Pause the video.", "media", local={"tool": "media",
                  "args": {"action": "pause"}}, claude=PAUSE)
        lab = label_one(rows, f=f, now=ts(60))
        self.assertEqual(lab.label, "confirmed")
        self.assertTrue(lab.signals["hearings_agree"])
        self.assertTrue(lab.signals["brains_agree"])
        self.assertEqual(lab.strength, 2)

    def test_full_screen_checked_and_agreed(self):
        args = {"app": "youtube", "action": "full_screen"}
        rows = [row(0, "Full screen the video.", "app_control", args,
                    heard_2="Full screen the video.")]
        f = facts(0, "Full screen the video.", "app_control",
                  local={"tool": "app_control", "args": args},
                  claude={"tool": "app_control", "args": args},
                  ok=["control: full_screen in youtube (f x1)"])
        lab = label_one(rows, f=f, now=ts(60))
        self.assertEqual(lab.label, "confirmed")
        self.assertEqual(lab.strength, 3)

    def test_talk_both_models_ignored(self):
        rows = [row(0, "Okay.", "ignore", {}, outcome="ignored", wake=UNSURE)]
        f = facts(0, "Okay.", "ignore", local={"tool": "ignore", "args": {}},
                  claude={"tool": "ignore", "args": {}})
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "confirmed")

    def test_a_name_ignored_is_not_plainly_talk(self):
        rows = [row(0, "Thanks, Martify.", "ignore", {}, outcome="ignored", wake=UNSURE)]
        f = facts(0, "Thanks, Martify.", "ignore", local={"tool": "ignore", "args": {}},
                  claude={"tool": "ignore", "args": {}})
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")


class WrongTest(unittest.TestCase):
    def test_correction(self):
        rows = [row(0, "Open things school on YouTube.", "youtube_open", {"query": "school"}),
                row(13, 'Change the search to "Think School" on this tab.', "youtube_play",
                    {"query": "Think School"})]
        lab = label_one(rows, now=ts(100))
        self.assertEqual(lab.label, "wrong")
        self.assertIn("corrected", lab.evidence[0])

    def test_paused_what_it_started(self):
        rows = [row(0, "All the video.", "media", {"action": "play", "app": "youtube"}),
                row(11, "Pause the video.", "media", PAUSE["args"])]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_a_bare_hey_jarvis_pause_counts_as_undo(self):
        rows = [row(0, "Play the YouTube video.", "youtube_play", {"query": "X"}),
                {"t": at(8), "heard": "(Hey Jarvis while a video or song was playing)",
                 "tool": "media", "source": "wake", "args": {"action": "pause"},
                 "outcome": "paused"}]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_moved_again_inside_a_two_step_command(self):
        # 23:57: "second monitor" went to screen 1; 21 s later he moved it to 2 (in steps).
        rows = [row(0, "transfer my video that I'm playing on my second monitor", "window",
                    {"action": "move", "app": "Brave", "monitor": 1}),
                row(21, "Shift the video that I was playing on monitor to and play it",
                    "steps", {"steps": [{"tool": "window", "args": {"action": "move",
                                                                     "app": "Brave",
                                                                     "monitor": 2}},
                                        {"tool": "video", "args": {"query": "x"}}]})]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_said_again(self):
        rows = [row(0, "Pause the video.", "media", {"action": "pause", "app": "video player"},
                    outcome="done: Video Player isn't playing."),
                row(14, "Pause the video.", "media", {"action": "pause", "app": "video player"})]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_stopped_and_replaced(self):
        self.assertEqual(label_one([row(0, "Play X.", "youtube_play", {"query": "X"},
                                        outcome="stopped")]).label, "wrong")
        self.assertEqual(label_one([row(0, "Play X.", "youtube_play", {"query": "X"},
                                        replaced="a second Hey Jarvis")]).label, "wrong")

    def test_terminate_right_after(self):
        rows = [row(0, "Play the Sidemen video.", "youtube_play", {"query": "Sidemen"}),
                row(4, "Terminate.", None, None, outcome="stopped")]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_only_the_next_real_command_is_judged(self):
        # 23:20: an ignored "Hey, Javis." then a command, then a correction of that one.
        rows = [row(0, "Hey, Javis.", "ignore", {}, outcome="ignored"),
                row(8, "Open things school on YouTube.", "youtube_open", {"query": "school"}),
                row(21, 'Change the search to "Think School".', "youtube_play",
                    {"query": "Think School"})]
        self.assertNotEqual(label_one(rows, now=ts(100)).label, "wrong")

    def test_talk_in_between_doesnt_hide_a_retry(self):
        rows = [row(0, "Play Netflix.", "media", {"action": "play", "app": "netflix"}),
                row(5, "Okay.", "ignore", {}, outcome="ignored"),
                row(12, "Play Netflix.", "media", {"action": "play", "app": "netflix"})]
        self.assertEqual(label_one(rows, now=ts(100)).label, "wrong")


class UnknownTest(unittest.TestCase):
    def _agreed(self, heard, tool, args, **kw):
        rows = [row(0, heard, tool, args, heard_2=heard, **kw)]
        f = facts(0, heard, tool, local={"tool": tool, "args": args},
                  claude={"tool": tool, "args": args})
        return rows, f

    def test_unsure_wake_is_never_confirmed(self):
        rows, f = self._agreed("Pause the video.", "media", PAUSE["args"], wake=UNSURE)
        f.ok.append("check: ok YouTube paused")           # every signal holds
        lab = label_one(rows, f=f, now=ts(60))
        self.assertEqual(lab.strength, 3)
        self.assertEqual(lab.label, "unknown")

    def test_answer_to_a_question(self):
        rows, f = self._agreed("The second one.", "youtube_play", {"query": "X"})
        rows[0]["answering"] = "Which one?"
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")

    def test_two_asks_one_action(self):
        args = {"app": "youtube", "action": "exit_full_screen"}
        rows, f = self._agreed("exit full screen and play the second video on my YouTube",
                               "app_control", args)
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")

    def test_inside_the_window(self):
        rows, f = self._agreed("Pause the video.", "media", PAUSE["args"])
        self.assertEqual(label_one(rows, f=f, now=ts(10)).label, "unknown")

    def test_came_back_to_it(self):
        rows = [row(0, "Play the second video from my screen.", "video", {"query": "A"},
                    heard_2="Play the second video from my screen."),
                row(14, "On the Think School tab, play the second video.", "video",
                    {"query": "A"})]
        f = facts(0, rows[0]["heard"], "video", local={"tool": "video", "args": {"query": "A"}},
                  claude={"tool": "video", "args": {"query": "A"}})
        lab = label_one(rows, f=f, now=ts(100))
        self.assertEqual(lab.label, "unknown")
        self.assertIn("came back", lab.evidence[0])

    def test_a_plain_done_is_not_a_check(self):
        # 20:07: Netflix ignored Windows' play and the outcome still said "done".
        rows = [row(0, "Play Netflix.", "media", {"action": "play", "app": "netflix"},
                    heard_2="Play Netflix.")]
        lab = label_one(rows, now=ts(60))
        self.assertEqual(lab.label, "unknown")
        self.assertFalse(lab.signals["action_checked"])

    def test_check_must_find_what_he_asked_for(self):
        args = {"name": "YouTube ThinkSchool"}
        rows = [row(0, "Open Think School on YouTube.", "open_app", args,
                    heard_2="Open Think School on YouTube.")]
        f = facts(0, rows[0]["heard"], "open_app", ok=[
            "browser: switched to the open tab for 'YouTube'"])
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")

    def test_problem_outcome(self):
        rows, f = self._agreed("Pause the VLC.", "media",
                               {"action": "pause", "app": "video player"},
                               outcome="done: Video Player isn't playing.")
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")

    def test_no_wake_scores(self):
        rows, f = self._agreed("Pause the video.", "media", PAUSE["args"], wake=None)
        self.assertEqual(label_one(rows, f=f, now=ts(60)).label, "unknown")


class LogTest(unittest.TestCase):
    LINES = [
        "2026-11-17 21:00:00,100 INFO wake 0.41, voice 0.70",
        "2026-11-17 21:00:02,000 INFO final 'Open Spotify and play you by Dalton Oliver.' "
        "(232 ms; second hearing 'x')",
        '2026-11-17 21:00:02,600 INFO model 607 ms: {"tool": "spotify_play", "args": '
        '{"query": "You by Dalton Oliver", "kind": "track"}}',
        '2026-11-17 21:00:03,800 INFO claude 1847 ms: {"tool": "spotify_play", "args": '
        '{"query": "You by Don Tolliver", "kind": "track"}}',
        "2026-11-17 21:00:03,801 INFO heard 'Open Spotify and play you by Dalton Oliver.' -> "
        "spotify_play {'query': 'You by Don Tolliver', 'kind': 'track'} (model)",
        "2026-11-17 21:00:10,000 INFO spotify: played top result 'Every Night (feat. Don "
        "Toliver) Song • Offset Don Toliver' for 'You by Don Tolliver'",
        "2026-11-17 21:00:30,000 INFO wake 0.30, voice 0.70",
        "2026-11-17 21:00:33,000 INFO final 'Pause the video.' (150 ms)",
        "2026-11-17 21:00:33,500 INFO heard 'Pause the video.' -> media {'action': 'pause'} "
        "(local-first)",
        '2026-11-17 21:00:34,900 INFO claude 1400 ms: {"tool": "media", "args": '
        '{"action": "pause", "app": "youtube"}}',
        "2026-11-17 21:00:35,000 INFO check: ok YouTube paused",
    ]

    def test_parse_and_attach(self):
        fs = confirm.parse_log(self.LINES)
        self.assertEqual(len(fs), 2)
        sp, pa = fs
        self.assertEqual(sp.local[0]["args"]["query"], "You by Dalton Oliver")
        self.assertEqual(sp.claude[0]["args"]["query"], "You by Don Tolliver")
        self.assertTrue(sp.bad and not sp.ok)       # the artist, not the song
        self.assertEqual(pa.source, "local-first")
        self.assertEqual(pa.claude[0]["args"]["app"], "youtube")   # Claude came after
        self.assertTrue(pa.ok)
        rows = [{"t": "2026-11-17 21:00:01", "heard": "Open Spotify and play you by Dalton "
                 "Oliver.", "tool": "spotify_play"},
                {"t": "2026-11-17 21:00:32", "heard": "Pause the video.", "tool": "media"},
                {"t": "2026-11-17 22:00:00", "heard": "Pause the video.", "tool": "media"}]
        att = confirm.attach(rows, fs)
        self.assertIs(att[0], sp)
        self.assertIs(att[1], pa)
        self.assertIsNone(att[2])

    def test_label_all_runs_on_rows(self):
        rows = [row(0, "Pause the video.", "media", PAUSE["args"], heard_2="Pause the video."),
                row(40, "Play Netflix.", "media", {"action": "play", "app": "netflix"})]
        labs = confirm.label_all(rows, now=ts(200))
        self.assertEqual(len(labs), 2)
        self.assertTrue(all(lb.label in ("confirmed", "wrong", "unknown") for lb in labs))


class MediaCheckTest(unittest.TestCase):
    class S:
        def __init__(self, app, playing):
            self.app, self.playing = app, playing
            self.status = "Playing" if playing else "Paused"

        def matches(self, want):
            return not want or want in self.app

    def test_pause_and_play(self):
        yt = [self.S("youtube", False), self.S("spotify", True)]
        self.assertTrue(confirm.media_check("media", {"action": "pause", "app": "youtube"}, yt))
        self.assertFalse(confirm.media_check("media", {"action": "play", "app": "youtube"}, yt))
        self.assertIsNone(confirm.media_check("media", {"action": "pause", "app": "vlc"}, yt))
        self.assertIsNone(confirm.media_check("window", {"action": "move"}, yt))


if __name__ == "__main__":
    unittest.main()
