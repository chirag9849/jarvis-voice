""""Try again" (jarvis.again): the trigger, what is put back, and what Claude is told. Fakes only."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import again, apphooks, redact, stage
from jarvis.app import Jarvis
from jarvis.control_world import State, Tab, Win
from jarvis.memory import Memory

from tests.test_small import Base, answer, step


class Trigger(unittest.TestCase):
    def test_only_at_the_start_of_what_he_says(self):
        for words, more in (("try again", ""), ("Try that again.", ""), ("No, try again", ""), ("Hey Jarvis, try again", ""), ("phir se try karo", ""),
                            ("Dobara karo", ""), ("nahi, dobara karo", ""), ("फिर से ट्राई करो", ""), ("दोबारा करो", ""),
                            ("try again with Kesariya", "with Kesariya"), ("try again but on the left screen", "but on the left screen"),
                            ("Try again, I meant the second one", "I meant the second one"), ("phir se try karo, netflix pe", "netflix pe")):
            self.assertEqual(again.said(words), more, words)
        for words in ("play Try Again by Aaliyah", "press the Try again button", "click try again", "try again button dabao", "tell him to try again",
                      "try the other one", "dobara chalao", "again", "", None):
            self.assertIsNone(again.said(words), words)

    def test_undo_alone_is_a_whole_sentence(self):
        for words in ("undo that", "Undo it.", "Hey Jarvis, take it back", "no, take that back please", "wapas karo", "isko wapas kar do", "वापस करो"):
            self.assertTrue(again.mine(words), words)
        for words in ("undo", "undo the last sentence", "undo that change in the document", "take it back to the shop", "wapas karo mere paise", "play undo it"):
            self.assertFalse(again.mine(words), words)


def tab(i, title, showing=False, hwnd=1):
    return Tab(hwnd, title, showing=showing, id=i)


def pic(tabs=(), urls=None, windows=(), front="", volume=40, muted=False, players=None, his=()):
    return {"tabs": {t.id: t for t in tabs}, "urls": urls or {}, "windows": {w.id: (w, False, (w.screen, w.side, w.minimized)) for w in windows}, "front": front, "volume": volume,
            "muted": muted, "players": players or {}, "his": set(his)}


class Undo(unittest.TestCase):
    def setUp(self):
        self.done, self.url = [], {}
        pc = SimpleNamespace(address=lambda t: self.url.get(t.id, ""), show_tab=lambda t: "", unsaved=lambda w: False)
        world = SimpleNamespace(pc=pc, _closing={}, _act=self.act)
        self.boxes = {}
        self.drafts = False
        desk = SimpleNamespace(drafts=lambda hwnd: self.drafts, live=lambda r: SimpleNamespace(value=self.boxes[r], password=False, readonly=False), set_value=lambda r, v: self.boxes.__setitem__(r, v))
        self.redo = again.Redo(SimpleNamespace(world=world, desk=desk, _halt=lambda: None))

    def act(self, name, *args):
        self.done.append((name, *(getattr(a, "id", a) for a in args)))
        return True if name in ("close_quiet", "send_tab") else None

    def undo(self, before, after, now, did=("click",), urls=None, typed=()):
        with mock.patch.object(again, "picture", lambda _: now):
            return self.redo._undo({"before": before, "after": after, "did": list(did), "urls": urls or {}, "typed": list(typed)})

    def test_only_what_the_command_changed_goes_back(self):
        home, watch = "youtube.com/", "youtube.com/watch?v=a"
        before = pic([tab("t1", "YouTube", True)], {"t1": home}, volume=40)
        after = pic([tab("t1", "Song - YouTube"), tab("t2", "Netflix", True)], {"t2": "netflix.com/browse"}, volume=70)
        self.url = {"t1": watch}
        now = pic([*after["tabs"].values(), tab("t3", "Mail, his own")], after["urls"], volume=70)
        back, kept = self.undo(before, after, now, urls={"t1": [home, watch]})
        self.assertEqual(self.done, [("send_tab", "t1", "https://" + home), ("close_quiet", "t2"), ("show_tab", "t1"), ("volume", 40, 0, "")])
        self.assertEqual((back, kept), (["Put back the page, a tab it opened, the tab in front, the volume."], []))

    def test_a_tab_with_his_words_in_it_stays(self):
        self.drafts, after = True, pic([tab("t1", "ChatGPT", True)], {"t1": "chatgpt.com/"})
        self.assertEqual(self.undo(pic(), after, after), ([], ["a tab it opened"]))
        self.assertEqual(self.done, [])

    def test_a_tab_of_a_command_that_failed_is_known_as_opened(self):
        small = self.redo.small
        small.stat, small.line, small.did, small.asks, small.tidy = {}, "Claude stopped answering.", True, str, SimpleNamespace(urls={}, typings=[])
        small.world._opened, small.world._for = {}, {}
        with mock.patch.object(again, "picture", lambda _: pic([tab("his", "Mail"), tab("t2", "Netflix")])):
            self.redo.ran({**self.redo._new("open Netflix", "open Netflix", []), "before": pic([tab("his", "Mail")])}, "open Netflix", "")
        self.assertEqual(list(small.world._opened), ["t2"])

    def test_what_he_changed_since_stays(self):
        before = pic([tab("t1", "YouTube", True)], {"t1": "youtube.com/"}, volume=40)
        after = pic([tab("t1", "Song"), tab("t2", "Netflix", True)], {"t2": "netflix.com/browse"}, volume=70)
        self.url = {"t1": "youtube.com/feed/history"}                                  # he went on in the old tab
        now = pic([tab("t1", "History"), tab("t2", "Dark - Netflix", True)], {"t2": "netflix.com/watch/1"}, volume=20)
        back, kept = self.undo(before, after, now, urls={"t1": ["youtube.com/", "youtube.com/watch?v=a"]})
        self.assertEqual((self.done, back, kept), ([], [], []))

    def test_a_closed_tab_comes_back_and_typed_words_go(self):
        before = pic([tab("t1", "YouTube", True), tab("t2", "Netflix")], {"t1": "youtube.com/"})
        after = pic([tab("t1", "YouTube", True)], {"t1": "youtube.com/"})
        self.boxes = {"a": "lofi", "b": "his own words"}
        back, _ = self.undo(before, after, after, urls={"t2": ["netflix.com/browse"] * 2}, typed=[("a", "", "lofi"), ("b", "", "lofi")])
        self.assertEqual(self.boxes, {"a": "", "b": "his own words"})
        self.assertEqual(self.done, [("reopen", "t2", "https://netflix.com/browse", True)])
        self.assertEqual(back, ["Put back the typed text, a closed tab."])

    def test_windows_go_back_and_only_the_commands_own_one_is_closed(self):
        brave, note = Win(1, 1, "brave.exe", "Brave", screen=1, side="full", id="w1", front=True), Win(2, 2, "notepad.exe", "Notepad", screen=1, id="w2")
        before = pic(windows=[brave], front="w1")
        after = pic(windows=[Win(1, 1, "brave.exe", "Brave", screen=2, side="left", id="w1"), note], front="w2")
        self.undo(before, after, after, did=("open_app {'name': 'notepad'}",))
        self.assertEqual(self.done, [("close_window", "w2"), ("put_back", "w1", (1, "full", False)), ("bring", "w1")])
        del self.done[:]
        self.undo(before, after, after, did=("click {}",))                              # a window that came up by itself stays
        self.assertNotIn(("close_window", "w2"), self.done)


class Picture(unittest.TestCase):
    def test_tabs_that_were_not_read_in_time_make_no_picture(self):
        """An old list makes his own tab look like one the command opened, and "undo that" would close it."""
        def look(*reads):
            left = [State(tabs=[tab("t1", "YouTube")], tabs_ok=ok, stale=old) for ok, old in reads]
            pc = SimpleNamespace(address=lambda t: "", placement=lambda w: None, _muted=lambda: False)
            world = SimpleNamespace(pc=pc, _changed=lambda: None, _his_hand=set(), snapshot=lambda s: left.pop(0))
            with mock.patch("jarvis.media.shared", lambda: SimpleNamespace(sessions=lambda: [])), mock.patch("jarvis.tools.system_volume", lambda: .4):
                return again.picture(SimpleNamespace(world=world))
        self.assertIsNone(look((False, False), (True, True)))
        self.assertEqual(list(look((False, False), (True, False))["tabs"]), ["t1"])

    def test_without_a_picture_nothing_is_put_back(self):
        redo = again.Redo(SimpleNamespace(world=None, desk=None))
        with mock.patch.object(again, "picture", lambda _: pic([tab("t1", "YouTube")])):
            self.assertEqual(redo._undo({"before": None, "after": pic([tab("t1", "YouTube")]), "did": [], "urls": {}, "typed": []}), ([], ["what the last one did"]))


class Terminate(Base):
    def test_it_ends_an_undo_and_a_try_again_halfway(self):
        """29 Dec 2026: the undo went on closing tabs and moving windows after "terminate"."""
        def act(name, *args):
            self.pressed.append(name)
            self.app._cancel.set()                           # he says it while the first thing is put back

        before, after = pic(volume=40), pic(volume=70, muted=True)
        self.app.small.world = SimpleNamespace(pc=SimpleNamespace(), _act=act)
        with mock.patch.object(again, "picture", lambda _: after):
            for words in ("undo that", "try again"):
                self.app._cancel.clear()
                self.pressed.clear()
                self.app.small.redo.last = {"order": "louder", "said": "louder", "tries": [], "did": [], "ended": "", "final": [], "typed": [],
                                            "before": before, "after": after, "urls": {}, "at": time.time()}
                self.assertEqual(self.app.small.command(words), "Stopped halfway.", words)
                self.assertEqual((self.pressed, self.asked), (["volume"], []), words)


class HandOver(Base):
    def setUp(self):
        super().setUp()
        self.undone, self.back = [], ["Put back a tab it opened."]
        for p in (mock.patch.object(again, "picture", lambda _: pic()), mock.patch.object(Jarvis, "_log_command"),
                  mock.patch.object(again.Redo, "_undo", lambda redo, rec: self.undone.append(rec["said"]) or (self.back, []))):
            p.start()
            self.addCleanup(p.stop)

    def command(self, words, *said, **meta):
        self.said[:], entry = said, {"heard": words}
        self.app._decide_and_act(words, 0, None, entry, {"strong": True, **meta})
        return entry

    def note(self, heard, did, ago=0.0):
        """What Jarvis noted for a command that was not the agent's."""
        self.app.memory.note(heard, did)
        self.app.memory.recent[-1]["at"] = time.time() - ago

    def box(self):
        return self.app._flash.call_args.args[0]

    def test_with_no_last_command_it_says_so_and_does_nothing(self):
        self.command("try again")
        self.assertEqual((self.asked, self.pressed, self.app.brain.decide.call_count, self.box()), ([], [], 0, again.NOTHING))

    def test_an_instant_command_is_tried_again_from_what_was_noted_and_a_second_time_knows_both(self):
        self.note("pause", "Media  ·  Pause", ago=30)
        self.command("try again, I meant mute", answer(step("done", text="Muted.")))
        self.assertEqual((self.asked[0]["model"], self.undone, self.pressed), ("claude-sonnet-5-6", [], []))
        for part in ('His order was: "pause"', "Media  ·  Pause", "Nothing is put back yet", "try again, I meant mute"):
            self.assertIn(part, self.words(0), part)
        self.note("try again, I meant mute", "On screen")            # Jarvis notes its own turns too: still one command
        self.command("try again", answer(step("done", text="Done.")))
        for part in ('His order was: "pause"', "Try 1:", 'Try 2 (after he said "try again, I meant mute")', "Muted."):
            self.assertIn(part, self.words(1), part)

    def test_undo_that_after_an_instant_command_is_handed_to_the_agent_once(self):
        self.back = []
        self.note("close this tab", "Close tab: Closed the \"Trains\" tab.", ago=20)
        self.command("undo that", answer(step("done", text="Reopened Trains.")))
        for part in ("take that back, and nothing else", '"close this tab"', 'Closed the "Trains" tab.', "Ctrl+Shift+T"):
            self.assertIn(part, self.words(0), part)
        self.assertEqual(self.box(), "Reopened Trains.")
        self.note("undo that", "On screen")
        self.command("undo that")
        self.assertEqual((len(self.asked), self.box()), (1, "There's nothing more to undo."))

    def test_what_is_gone_for_good_or_old_is_not_tried(self):
        for did, ago in (("Spotify  ·  Like", 0), ("done after 'allowed': Send \"hi\" to Asha?", 0), ("Media  ·  Pause", again.RECENT_S + 1)):
            self.note("do it", did, ago)
            self.command("undo that")
            self.assertEqual((self.asked, self.box()), ([], again.CANT), did)

    def test_something_else_run_since_is_the_last_command_and_the_agents_own_note_is_not(self):
        redo = self.app.small.redo
        self.said[:] = [answer(step("done", text="Closed."))]
        self.app.small.command("close the youtube tab")
        self.note("close the youtube tab", "On screen")
        self.assertIs(redo._last(), redo.last)
        self.note("mute", "Media  ·  Mute", ago=-6)
        self.assertEqual(redo._last()["order"], "mute")

    def test_a_command_nothing_noted_is_still_the_last_one(self):
        """Else "undo that" takes back the command before it."""
        self.note("pause", "Media  ·  Pause", ago=30)

        def quiet(text, hold, pending, entry, meta):
            entry.update(tool="tab_switch", args={"to": "Trains"}, outcome=said)
        for said, last in (("ignored: talk", "pause"), ("done", "go to the trains tab")):
            with mock.patch.object(self.app, "_decide_and_act", quiet):
                self.app._handle("go to the trains tab")
            self.assertEqual(self.app.small.redo._last()["order"], last)

    def test_a_password_he_typed_is_not_in_the_note(self):
        redact.hold("Blue-Kite-77")
        self.addCleanup(redact.clear)
        real = SimpleNamespace(_lock=threading.Lock(), recent=[], data={}, save=lambda: None)
        Memory.note(real, "type my password Blue-Kite-77", "type_text {'text': 'Blue-Kite-77'}: done")
        self.assertEqual(len(real.recent), 1)
        self.assertNotIn("Blue-Kite-77", str(real.recent))

    def test_a_like_is_for_good_and_his_liked_songs_are_not(self):
        for did in ("Spotify  ·  Like", "media {'action': 'like'}: done", "Liked this video.", "done after 'allowed': Send \"hi\"?", "x: Deleted it"):
            self.assertTrue(again.FINAL.search(did), did)
        for did in ("spotify_play {'query': 'Liked Songs'}: done", "Spotify  ·  Like a Prayer", "Media  ·  Pause"):
            self.assertFalse(again.FINAL.search(did), did)

    def test_undo_that_stays_stages_when_stage_takes_it(self):
        with mock.patch.object(stage, "match", lambda text: ("move_windows", {"which": "back"})):
            self.assertIsNone(self.app.small.retry("undo that"))
            self.assertIsNotNone(self.app.small.retry("try again"))

    def test_try_again_after_an_open_question_asks_it_again_and_sets_nothing(self):
        asked = {"question": "Did you say volume 80 or volume 18?"}
        self.app.small.retry("try again", asked=asked["question"])          # what app._handle passes on
        got = []
        with mock.patch.object(Jarvis, "_ask_back", lambda app, text, question, *a, **k: got.append(question)):
            self.command("try again")
        self.said[:] = [answer(step("done", text="Set."))]           # with new words it goes to the agent
        self.note("volume eighty", "asked: Did you say volume 80 or volume 18?", ago=1)
        self.app.small.retry("try again, 18", asked=asked["question"])
        self.app.small.command("try again, 18")
        self.assertIn("try again, 18", self.words(0))

    def test_try_again_from_telegram_goes_the_same_way(self):
        a = self.app
        a._busy, a.shutdown = threading.Lock(), mock.Mock()
        a.tools.screen_allowed = a.tools.delete_allowed = a.tools.email_allowed = False
        self.note("pause", "Media  ·  Pause", ago=30)
        self.said[:], rows = [answer(step("done", text="Muted."))], []
        # the phone reaches the agent only with full access, which config.example.toml (every copy but his) leaves off
        with mock.patch.object(apphooks.AppHooks, "_full_access", return_value=True), \
                mock.patch.object(Jarvis, "_log_command", lambda _, row: rows.append(row)):
            out = apphooks.AppHooks(a).run_command("try again, I meant mute", source="telegram")
        self.assertEqual((out, self.asked[0]["model"]), ("Muted.", "claude-sonnet-5-6"))
        self.assertIn('His order was: "pause"', self.words(0))
        self.assertEqual([r["again"]["first"] for r in rows if "again" in r], ["pause"])

    def test_a_yes_of_the_first_try_is_not_carried_over_and_what_was_sent_is_said(self):
        self.note("send hi to Asha, allowed, allowed", "done after 'allowed': Send \"hi\" to Asha?", ago=10)
        self.command("try again", answer(step("done", text="Looked.")))
        self.assertEqual((self.app.small.yes, self.app.small.ahead), (False, 0))
        self.assertIn('His order was: "send hi to Asha"', self.words(0))
        self.assertIn("Done for good, never do it again", self.words(0))
        self.assertIn('Send "hi" to Asha', self.box())

    def test_undo_that_puts_back_without_claude_and_only_once(self):
        redo = self.app.small.redo
        redo.last = {"order": "open youtube", "said": "open youtube", "heard": "open youtube", "tries": [], "did": ["open"], "ended": "", "final": [],
                     "before": pic(), "at": time.time(), "alt": ""}
        self.command("undo that")
        self.assertEqual(self.box(), "Put back a tab it opened.")
        self.command("undo that")
        self.assertEqual((self.box(), self.asked, self.undone), ("There's nothing more to undo.", [], ["open youtube"]))
        redo.last = None
        self.command("take it back")
        self.assertEqual(self.box(), "There's nothing to undo.")


if __name__ == "__main__":
    unittest.main()
