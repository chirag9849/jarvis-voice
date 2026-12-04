"""2026-11-18 15:28 (owner: "when I asked it to switch Wi-Fi, it didn't even open the
Wi-Fi section to change it first. If I kept that tab open, then it changed the Wi-Fi.
Then, when I asked it to open Brave, it didn't bring it to the foreground"), and the other
misses in the log since 14:46: "play the voice note from Ankit" dropped, "open the first
YouTube tab" pressed next tab, WhatsApp's search box taken for a message box.

Fakes only: no real Wi-Fi, windows, focus or Claude."""
import threading
import unittest
from unittest import mock

from jarvis import agent, brain, browser, tools, winfocus


class FakeWifi:
    """netsh as Windows answers it: a network can be joined only once a scan saw it."""

    def __init__(self, in_range=True, scanned=False, current="Home", joins=True):
        self.in_range, self.scanned = in_range, scanned
        self.current, self.joins = current, joins
        self.connects = 0
        self.scans = 0

    def scan(self):
        self.scans += 1
        if self.in_range:
            self.scanned = True
        return True

    def netsh(self, *args):
        if args[:2] == ("show", "profiles"):
            return ("    All User Profile     : Home\n"
                    "    All User Profile     : Priya Nair\n")
        if args[:2] == ("show", "interfaces"):
            return (f"    SSID                   : {self.current}\n"
                    "    BSSID                  : aa:bb:cc:dd:ee:ff\n")
        if args[:2] == ("show", "networks"):
            out = "SSID 1 : Home\n    Network type            : Infrastructure\n"
            return out + ("SSID 2 : Priya Nair\n" if self.scanned else "")
        if args[0] == "connect":
            self.connects += 1
            if not self.scanned:
                return ('The network specified by profile "Priya Nair" is not available '
                        "to connect.\n")
            if self.joins:
                self.current = "Priya Nair"
            return "Connection request was completed successfully.\n"
        raise AssertionError(args)


class WifiTest(unittest.TestCase):
    def connect(self, w, stopped=False):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        t.cancel = mock.Mock()
        t.cancel.wait.return_value = stopped
        t.cancel.is_set.return_value = stopped
        with mock.patch.object(tools.Tools, "_netsh", new=mock.Mock(side_effect=w.netsh)), \
                mock.patch.object(tools.Tools, "wifi_scan", new=mock.Mock(side_effect=w.scan)):
            return t._wifi_connect("Priya Nair").run()

    def test_not_in_the_last_scan_scans_first(self):
        # 15:27:05: "Couldn't connect to Priya Nair. It may be out of range."
        w = FakeWifi(scanned=False)
        self.assertEqual(self.connect(w), "Connected to Priya Nair.")
        self.assertEqual((w.scans, w.connects), (1, 1))

    def test_already_seen_connects_at_once(self):
        w = FakeWifi(scanned=True)
        self.assertEqual(self.connect(w), "Connected to Priya Nair.")
        self.assertEqual((w.scans, w.connects), (0, 1))

    def test_a_failed_join_scans_and_tries_again(self):
        w = FakeWifi(scanned=True, joins=False)
        self.assertIn("Couldn't connect", self.connect(w))
        self.assertEqual((w.scans, w.connects), (1, 2))

    def test_out_of_range_says_so(self):
        w = FakeWifi(in_range=False)
        self.assertEqual(self.connect(w),
                         "Couldn't connect to Priya Nair. It may be out of range.")
        self.assertEqual((w.scans, w.connects), (2, 2))

    def test_already_on_it(self):
        w = FakeWifi(current="Priya Nair")
        self.assertEqual(self.connect(w), "Already on Priya Nair.")
        self.assertEqual((w.scans, w.connects), (0, 0))

    def test_terminate_stops_it(self):
        w = FakeWifi(scanned=False)
        self.assertIsNone(self.connect(w, stopped=True))
        self.assertEqual(w.connects, 0)


class FrontBraveTest(unittest.TestCase):
    """15:27:54 "Open Brave and search Krillian" with Quick settings in front: one try,
    never checked. Now tries until Brave is in front, the third try the hard way."""

    def front(self, fronts, windows=None, wait=4.0):
        seq = iter(fronts)
        state = {"front": next(seq)}
        forced = []

        def bring(hwnd, force=False):
            forced.append(force)
            state["front"] = next(seq, state["front"])
            return state["front"] == "brave.exe"
        now = {"t": 0.0}

        def sleep(s):
            now["t"] += s
        win = mock.Mock(NativeWindowHandle=77)
        wins = mock.Mock(side_effect=windows) if windows else mock.Mock(return_value=[win])
        with mock.patch.object(browser, "_front_exe", side_effect=lambda: state["front"]), \
                mock.patch.object(browser, "app_windows", wins), \
                mock.patch.object(browser, "bring_to_front", side_effect=bring):
            ok = browser.front_brave(wait, sleep=sleep, clock=lambda: now["t"])
        return ok, forced

    def test_already_in_front(self):
        self.assertEqual(self.front(["brave.exe"]), (True, []))

    def test_third_try_is_the_hard_way(self):
        ok, forced = self.front(["shellhost.exe"] * 3 + ["brave.exe"])
        self.assertEqual((ok, forced), (True, [False, False, True]))

    def test_never_comes_up_is_logged(self):
        with self.assertLogs("jarvis", "INFO") as logs:
            ok, forced = self.front(["shellhost.exe"], wait=1.0)
        self.assertFalse(ok)
        self.assertGreaterEqual(len(forced), 3)
        self.assertIn("couldn't bring Brave to the front", "\n".join(logs.output))

    def test_waits_for_a_starting_brave(self):
        win = mock.Mock(NativeWindowHandle=77)
        ok, forced = self.front(["explorer.exe", "brave.exe"],
                                windows=[[], [], [win], [win]])
        self.assertEqual((ok, forced), (True, [False]))


class FakeUser32:
    def __init__(self, front=1, allow=False, restore_works=False, zoomed=True):
        self.front, self.allow, self.restore_works, self.zoomed = \
            front, allow, restore_works, zoomed
        self.restored = False
        self.shown = []

    def IsIconic(self, h):
        return 0

    def GetForegroundWindow(self):
        return self.front

    def SwitchToThisWindow(self, h, alt):
        if self.allow:
            self.front = h

    def GetWindowThreadProcessId(self, h, p):
        return 5

    def AttachThreadInput(self, a, b, attach):
        return 1

    def SetForegroundWindow(self, h):
        if self.allow or self.restored:
            self.front = h

    def BringWindowToTop(self, h):
        return 1

    def IsZoomed(self, h):
        return int(self.zoomed)

    def ShowWindow(self, h, cmd):
        self.shown.append(cmd)
        if cmd in (winfocus.SW_RESTORE, winfocus.SW_SHOWMAXIMIZED) and self.restore_works:
            self.restored = True


class BringToFrontTest(unittest.TestCase):
    def bring(self, u, hwnd=77, force=False):
        with mock.patch.object(winfocus, "user32", u):
            return winfocus.bring_to_front(hwnd, force=force)

    def test_normal_way(self):
        u = FakeUser32(allow=True)
        self.assertTrue(self.bring(u))
        self.assertEqual(u.shown, [])

    def test_refused_without_force_never_minimises(self):
        u = FakeUser32(restore_works=True)
        self.assertFalse(self.bring(u))
        self.assertEqual(u.shown, [])

    def test_force_minimises_and_restores_maximised(self):
        u = FakeUser32(restore_works=True, zoomed=True)
        self.assertTrue(self.bring(u, force=True))
        self.assertEqual(u.shown, [winfocus.SW_MINIMIZE, winfocus.SW_SHOWMAXIMIZED])

    def test_force_keeps_a_normal_window_normal(self):
        u = FakeUser32(restore_works=True, zoomed=False)
        self.assertTrue(self.bring(u, force=True))
        self.assertEqual(u.shown, [winfocus.SW_MINIMIZE, winfocus.SW_RESTORE])

    def test_already_in_front_and_no_window(self):
        self.assertTrue(self.bring(FakeUser32(front=77), force=True))
        self.assertFalse(self.bring(FakeUser32(), hwnd=0, force=True))


class OpenRunningAppTest(unittest.TestCase):
    """"Open Brave" with Brave running started it again (a second window, rule 13); now
    its window comes to the front, and only an app that isn't running is started."""

    def launch(self, app, windows, comes_up=True):
        win = mock.Mock(NativeWindowHandle=77)
        with mock.patch.object(winfocus, "app_windows",
                               return_value=[win] if windows else []) as listed, \
                mock.patch.object(winfocus, "bring_up", return_value=comes_up) as up, \
                mock.patch.object(tools.os, "startfile") as start, \
                mock.patch.object(tools.subprocess, "Popen") as popen:
            tools.Tools._launch_app(app)
        return listed, up, start, popen

    def test_running_brave_comes_to_the_front(self):
        listed, up, start, popen = self.launch({"Name": "Brave", "AppID": "Brave"}, True)
        listed.assert_called_once_with("brave.exe")
        up.assert_called_once_with(77)
        start.assert_not_called()
        popen.assert_not_called()

    def test_brave_kept_behind_never_opens_a_second_window(self):
        _, _, start, popen = self.launch({"Name": "Brave", "AppID": "Brave"}, True,
                                         comes_up=False)
        start.assert_not_called()
        popen.assert_not_called()

    def test_closed_app_starts(self):
        _, up, _, popen = self.launch({"Name": "Brave", "AppID": "Brave"}, False)
        up.assert_not_called()
        self.assertIn("shell:AppsFolder\\Brave", popen.call_args.args[0][1])

    def test_exe_from_the_path(self):
        listed, _, start, _ = self.launch(
            {"Name": "VLC media player", "AppID": "D:\\Apps\\VLC\\vlc.exe"}, False)
        listed.assert_called_once_with("vlc.exe")
        start.assert_called_once_with("D:\\Apps\\VLC\\vlc.exe")

    def test_file_explorer_always_opens_a_window(self):
        listed, _, _, popen = self.launch(
            {"Name": "File Explorer", "AppID": "Microsoft.Windows.Explorer"}, True)
        listed.assert_not_called()
        popen.assert_called_once()

    def test_bring_up_tries_then_forces(self):
        calls = []

        def bring(hwnd, force=False):
            calls.append(force)
            return len(calls) == 3
        with mock.patch.object(winfocus, "bring_to_front", side_effect=bring):
            self.assertTrue(winfocus.bring_up(5, sleep=lambda s: None))
        self.assertEqual(calls, [False, False, True])


class VoiceNoteTest(unittest.TestCase):
    """15:19:10 "Play the voice note from Ankit Chakraborty." -> screen_task, then
    dropped ("no words ask for screen_task")."""

    def test_whose_voice_note(self):
        cases = {"Play the voice note from Ankit Chakraborty.": "Ankit Chakraborty",
                 "Play the voice note from Arijit Chakraborty on WhatsApp.":
                     "Arijit Chakraborty",
                 "Play Ankit's voice note": "Ankit",
                 "play Ankit’s latest voice message": "Ankit",
                 "Hey Jarvis, play the latest voice message from Mom": "Mom",
                 "play my voice note": None, "play the voice note": None,
                 "play the next song": None}
        for said, who in cases.items():
            self.assertEqual(brain.voice_note_from(said), who, said)

    def test_screen_task_becomes_the_chat(self):
        self.assertEqual(brain.sanity_check(
            "Play the voice note from Ankit Chakraborty.", "screen_task",
            {"goal": "Play the voice note from Ankit Chakraborty in WhatsApp",
             "app": "whatsapp"}, None),
            ("whatsapp_open", {"contact": "Ankit Chakraborty", "voice_note": True}))

    def test_keeps_the_models_spelling(self):
        self.assertEqual(brain.sanity_check(
            "Play the voice note from Arijit Chakraborty on WhatsApp.", "whatsapp_open",
            {"contact": "Ankit Chakraborty"}, None),
            ("whatsapp_open", {"contact": "Ankit Chakraborty", "voice_note": True}))

    def make(self, number=None, ready=True):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": "x", "country_code": "91"}, "whatsapp": {"web": True}}
        t.memory = mock.Mock()
        t.memory.contact.return_value = number
        t.cancel = threading.Event()
        t._browse_how = mock.Mock(return_value="switched")
        t._screen_ready = lambda: ready
        t._run_screen = mock.Mock(return_value="Playing.")
        return t

    def run_plan(self, t, contact):
        with mock.patch.object(t.cancel, "wait", return_value=False):
            return t.plan("whatsapp_open", {"contact": contact, "voice_note": True}).run()

    def test_saved_number_opens_the_chat_then_plays(self):
        t = self.make("9800000000")
        self.assertEqual(self.run_plan(t, "Mom"), "Playing.")
        t._browse_how.assert_called_once_with(
            "https://web.whatsapp.com/send?phone=919800000000", None)
        goal, app, grants = t._run_screen.call_args.args
        self.assertEqual(app, "whatsapp")
        self.assertIn("newest voice note", goal)
        self.assertNotIn("search box", goal)
        self.assertEqual(grants, [{"kind": "open_chat", "to": "Mom",
                                   "host": "web.whatsapp.com"}])

    def test_no_number_searches_then_plays(self):
        t = self.make()
        self.run_plan(t, "Ankit Chakraborty")
        t._browse_how.assert_called_once_with("https://web.whatsapp.com", "WhatsApp")
        goal = t._run_screen.call_args.args[0]
        self.assertIn("type Ankit Chakraborty", goal)
        self.assertIn("newest voice note", goal)
        self.assertIn("never send anything", goal)

    def test_without_the_screen_helper_the_chat_still_opens(self):
        t = self.make("9800000000", ready=False)
        self.run_plan(t, "Mom")
        t._run_screen.assert_not_called()
        t._browse_how.assert_called_once_with(
            "https://web.whatsapp.com/send?phone=919800000000", None)


class YouTubeTabTest(unittest.TestCase):
    def test_first_youtube_tab_is_that_tab(self):
        # 15:05:15: app_control next_tab.
        self.assertEqual(brain.sanity_check(
            "Open the first YouTube tab for me.", "app_control",
            {"app": "brave", "action": "next_tab"}, None),
            ("pick_video", {"n": 1, "tabs": True}))

    def test_plain_tab_keys(self):
        # Brave's own tabs by number (2026-11-18 sweep: "switch to the second tab" was
        # ctrl+tab); "next tab" stays next.
        for said, action in (("Switch to the next tab.", "next_tab"),
                             ("Switch to the first tab.", "tab_1"),
                             ("switch to the second tab", "tab_2")):
            self.assertEqual(brain.sanity_check(
                said, "app_control", {"app": "brave", "action": "next_tab"}, None),
                ("app_control", {"app": "brave", "action": action}), said)

    def test_first_youtube_tab_over_brave_tab_1(self):
        # Live re-check 2026-11-18: Claude chose the new tab_1 for it.
        self.assertEqual(brain.sanity_check(
            "Open the first YouTube tab for me.", "app_control",
            {"app": "brave", "action": "tab_1"}, None),
            ("pick_video", {"n": 1, "tabs": True}))

    def test_video_tab_is_a_youtube_tab(self):
        self.assertEqual(brain.sanity_check(
            "open the second video tab", "app_control",
            {"app": "brave", "action": "next_tab"}, None),
            ("pick_video", {"n": 2, "tabs": True}))


class SweepTest(unittest.TestCase):
    """The 2026-11-18 sweep through the real brain (four helpers: streams, chats, email,
    browsing): what the checks after the model now do with its choices."""
    DRAFT = {"tool": "email_draft", "args": {}, "age": 20, "did": "Gmail draft"}

    def check(self, said, tool, args, last=None):
        return brain.sanity_check(said, tool, args, None, last=last)

    def test_chat_messages_are_requests(self):
        for said, msg, to in (("text Mom on WhatsApp saying I'll be late", "I'll be late",
                               "Mom"),
                              ("DM Sahil on Instagram saying where are you",
                               "where are you", "Sahil"),
                              ("Mummy ko WhatsApp pe bol do ki main aa raha hoon",
                               "main aa raha hoon", "Mummy")):
            args = {"goal": said, "app": "whatsapp", "message": msg, "to": to}
            self.assertEqual(self.check(said, "screen_task", dict(args)),
                             ("screen_task", args), said)

    def test_send_it_after_a_draft_is_never_sent(self):
        from jarvis.agent import NO_SEND_MSG, is_refusal
        for said, tool, args in (("yeah send it now", "screen_task",
                                  {"goal": "yeah send it now"}),
                                 ("send it", "ask", {"question": "What should it say?"}),
                                 ("press send", "screen_task", {"goal": "press send"})):
            self.assertEqual(self.check(said, tool, args, self.DRAFT),
                             ("answer", {"text": NO_SEND_MSG}), said)
        self.assertTrue(is_refusal(NO_SEND_MSG))           # the red box (a design rule)
        self.assertEqual(agent.hard_request("yeah send it now", screen=True), "email")
        self.assertIsNone(agent.hard_request("send hi to Priya on WhatsApp",
                                             screen=True))

    def test_remarks_and_plans_are_ignored(self):
        for said, tool, args in (("That video was so funny, I can't believe it", "answer",
                                  {"text": "Haha, right?"}),
                                 ("I need to email him later", "ask",
                                  {"question": "Who should it go to?"}),
                                 ("I'll text her tomorrow", "screen_task",
                                  {"goal": "text her", "app": "whatsapp"})):
            self.assertEqual(self.check(said, tool, args), ("ignore", {}), said)
        for said, tool, args in (("what time is it", "answer", {"text": "5 pm"}),
                                 ("aaj mausam kaisa hai", "answer", {"text": "Sunny."}),
                                 ("play something", "ask", {"question": "What?"})):
            self.assertEqual(self.check(said, tool, args), (tool, args), said)

    def test_turn_it_off_never_turns_jarvis_off(self):
        self.assertEqual(self.check("turn it off", "jarvis_shutdown", {}),
                         ("ask", {"question": "Turn what off?"}))
        for said in ("shut down", "turn yourself off", "Jarvis, go to sleep"):
            self.assertEqual(self.check(said, "jarvis_shutdown", {}),
                             ("jarvis_shutdown", {}), said)

    def test_inbox_is_mail(self):
        self.assertEqual(self.check("check my inbox", "whatsapp_open", {}),
                         ("open_app", {"name": "email"}))
        self.assertEqual(self.check("check my messages", "whatsapp_open", {}),
                         ("whatsapp_open", {}))

    def test_site_search_is_a_request(self):
        args = {"query": "earbuds", "site": "Amazon"}
        self.assertEqual(self.check("earbuds on Amazon", "web_search", dict(args)),
                         ("web_search", args))

    def test_a_password_is_never_kept(self):
        from jarvis.agent import HARD_MSG
        for tool in ("ignore", "remember"):
            self.assertEqual(self.check("remember that my Wi-Fi password is hunter2", tool,
                                        {}), ("answer", {"text": HARD_MSG}), tool)
        self.assertTrue(brain.must_refuse("remember that my wi-fi password is hunter2"))

    def test_chat_admin_and_calls_are_hard(self):
        for said in ("block Rohan on WhatsApp", "forward this message to Karan",
                     "call Mom on WhatsApp", "video call Priya",
                     "leave the college friends group", "report this contact"):
            self.assertEqual(agent.hard_request(said), "chat", said)
        from jarvis.agent import HARD_MSG
        self.assertEqual(brain.sanity_check("Call Mom on WhatsApp.", "whatsapp_open",
                                            {"contact": "Mom"}, None),
                         ("answer", {"text": HARD_MSG}))
        for said in ("report the weather", "block ads on YouTube",
                     "skip forward 10 seconds", "forward the video a minute"):
            self.assertIsNone(agent.hard_request(said), said)

    def test_group_names_without_the_word_group(self):
        self.assertTrue(agent.ScreenTask._names_in("college friends group",
                                                   "College Friends"))
        self.assertFalse(agent.ScreenTask._names_in("college friends", "College"))


class ChatSearchBoxTest(unittest.TestCase):
    """15:19:30: "refused type 'Ankit Chakraborty'": WhatsApp Web's search box says
    "chat", which made it a message box."""

    def test_labels(self):
        cases = {"Search or start a new chat": True, "Search input textbox": True,
                 "Search": True, "Search chats": True, "Type a message": False,
                 "Search messages": False, "Reply to message": False,
                 "Message @rohan": False, "Address and search bar": False}
        for name, want in cases.items():
            focus = {"type": "EditControl", "name": name, "aid": "", "cls": "",
                     "hwnd": 5}
            self.assertEqual(agent.is_search_box(focus, 5), want, name)


if __name__ == "__main__":
    unittest.main()
