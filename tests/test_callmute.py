"""His mic and camera in an open call (jarvis.callmute).

Fakes only: a fake WORLD with made-up windows and buttons. No real window, button, key,
microphone or browser is touched.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import callmute as C, catalog, commands, control_gate, extras, learnlocal, selflearn
from jarvis.tools import ToolError

MEET_URL = "meet.google.com/abc-defg-hij"
TEAMS_WEB_URL = "teams.microsoft.com/v2/"
FLIPS = {"Mute mic (Ctrl+Shift+M)": "Unmute mic (Ctrl+Shift+M)",
         "Turn camera off (Ctrl+Shift+O)": "Turn camera on (Ctrl+Shift+O)",
         "Turn off microphone (ctrl + d)": "Turn on microphone (ctrl + d)",
         "Turn off camera (ctrl + e)": "Turn on camera (ctrl + e)",
         "Mute, currently unmuted, Alt+A": "Unmute, currently muted, Alt+A",
         "Stop Video, Alt+V": "Start Video, Alt+V", "Mute": "Unmute"}
FLIPS.update({v: k for k, v in FLIPS.items()})
TEAMS = ["Mute mic (Ctrl+Shift+M)", "Turn camera off (Ctrl+Shift+O)", "Leave (Ctrl+Shift+H)"]
MEET = ["Turn off microphone (ctrl + d)", "Turn off camera (ctrl + e)", "Leave call"]
ZOOM = ["Mute, currently unmuted, Alt+A", "Stop Video, Alt+V", "End"]


class Button:
    def __init__(self, name, in_list=False, showing=True):
        self.name, self.in_list, self.showing = name, in_list, showing


class Fake:
    def __init__(self):
        self.wins, self.urls, self.btns = [], {}, {}
        self.pressed, self.keys, self.raised = [], [], []
        self.front, self.now = 99, 0.0
        self.invoke_works, self.press_takes, self.can_front, self.game = True, True, True, False
        self.app, self.tabs = "", []

    def add(self, hwnd, exe, title, names, url=None):
        self.wins.append((hwnd, exe, title))
        self.btns[hwnd] = [n if isinstance(n, Button) else Button(n) for n in names]
        if url is not None:
            self.urls[hwnd] = url
        return self

    def prepare(self):
        pass

    def windows(self):
        return list(self.wins)

    def url(self, hwnd):
        return self.urls.get(hwnd, "")

    def buttons(self, hwnd):
        return [(b, b.name) for b in self.btns.get(hwnd, [])]

    def in_list(self, ref):
        return ref.in_list

    def showing(self, ref):
        return ref.showing

    def press_button(self, ref):
        if not self.invoke_works:
            return False
        self.pressed.append(ref.name)
        if self.press_takes:
            ref.name = FLIPS[ref.name]
        return True

    def press_keys(self, hwnd, keys):
        if self.front != hwnd:
            raise RuntimeError("not in front")
        self.keys.append(keys)
        for b in self.btns[hwnd]:
            low = b.name.lower().replace(" ", "")
            if keys in low and self.press_takes:
                b.name = FLIPS[b.name]

    def foreground(self):
        return self.front

    def bring_up(self, hwnd):
        self.raised.append(hwnd)
        if self.can_front:
            self.front = hwnd
        return self.can_front

    def gaming(self):
        return self.game

    def call_app(self):
        return self.app

    def tab_titles(self):
        return list(self.tabs)

    def sleep(self, s):
        self.now += s

    def clock(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.w = Fake()
        p = mock.patch.object(C, "WORLD", self.w)
        p.start()
        self.addCleanup(p.stop)
        C.enable()
        self.addCleanup(C.stop)

    def say(self, text):
        got = C.match(text)
        self.assertTrue(got, text)
        return C.plan(*got).run()

    def teams(self, names=TEAMS, hwnd=1):
        return self.w.add(hwnd, "ms-teams.exe", "Weekly sync | Microsoft Teams", names)

    def meet(self, names=MEET, hwnd=2, url=MEET_URL):
        return self.w.add(hwnd, "brave.exe", "Meet - abc-defg-hij - Brave", names, url)

    def zoom(self, names=ZOOM, hwnd=3):
        return self.w.add(hwnd, "zoom.exe", "Zoom Meeting", names)


class Words(Base):
    def test_requests(self):
        mic_off, mic_on = ("mic", "off"), ("mic", "on")
        cam_off, cam_on = ("camera", "off"), ("camera", "on")
        for text, (what, to) in (
                ("Mute me.", mic_off), ("Jarvis, unmute me", mic_on), ("mute my mic", mic_off),
                ("Can you mute myself please", mic_off), ("unmute my microphone", mic_on), ("turn my mic off", mic_off),
                ("turn off my mic", mic_off), ("Turn my camera off", cam_off), ("turn my camera on", cam_on),
                ("turn off my camera", cam_off), ("turn the camera on", cam_on), ("Camera off.", cam_off),
                ("camera on", cam_on), ("turn my video off", cam_off), ("switch off my camera", cam_off)):
            self.assertEqual(C.match(text), ("call_mute", {"what": what, "to": to, "app": ""}), text)

    def test_the_app_named(self):
        for text, app in (("mute me in Teams", "teams"), ("mute me on the Zoom call", "zoom"),
                          ("camera off in Google Meet", "meet"), ("unmute me in the meeting", ""),
                          ("turn my camera off in Microsoft Teams", "teams")):
            self.assertEqual(C.match(text)[1]["app"], app, text)

    def test_near_misses(self):
        for text in ("mute", "mute it", "mute the sound", "mute Spotify", "mute the TV", "unmute", "mute the video",
                     "mute YouTube", "don't mute me", "do not turn my camera off", "am I muted?",
                     "did you mute me", "why is my mic muted", "how do I mute my mic in Zoom", "mute everyone",
                     "mute Rohan", "mute notifications", "tell him to mute his mic", "my camera is off",
                     "the camera was off the whole call", "turn off the mic", "turn off the video",
                     "open the camera", "turn off the camera app", "stop the video", "turn off my computer",
                     "can you hear me", "message Asha mute me", "mute me on YouTube"):
            self.assertIsNone(C.match(text), text)

    def test_plain_mute_keeps_its_meaning(self):
        for text, action in (("mute", "mute"), ("mute it", "mute"), ("mute the sound", "mute"), ("unmute", "unmute")):
            self.assertEqual(commands.match(text, "rules"), ("media", {"action": action}), text)
        self.assertIsNone(commands.match("mute me", "rules"))

    def test_two_hearings(self):
        self.assertFalse(C.match("unmute me", "mute me"))
        self.assertIs(C.match("unmute me", "mute me"), False)
        self.assertIs(C.match("unmute me", "on mute knee"), False)          # opening his mic: both must say it
        self.assertIs(C.match("camera on", "camera one"), False)
        self.assertIs(C.match("on mute me", "unmute me"), False)            # either way round
        self.assertIs(C.match("is the camera on", "camera on"), False)
        self.assertIsNone(C.match("mute me", "mute knee"))                  # extras takes it when close
        self.assertEqual(C.match("mute me", "Mute me.")[0], "call_mute")

    def test_off_until_enabled(self):
        C.stop()
        self.assertIsNone(C.match("mute me"))

    def test_listed_everywhere(self):
        self.assertIn("callmute", extras.MODULES)
        self.assertEqual(catalog.FEATURE_MODULES["jarvis.callmute"], C.ACTIONS)
        with mock.patch.object(extras, "_on", True):
            self.assertEqual(extras.match("mute me")[0], "call_mute")
        self.assertIsNone(control_gate.tool("call_mute", {"to": "off"}, feature=True))
        self.assertIsNotNone(control_gate.tool("call_mute", {"to": "on"}, feature=True))
        self.assertIn("call_mute", learnlocal.NEVER_LOCAL)
        self.assertIn("call_mute", selflearn.NEVER)
        with self.assertRaises(ToolError):
            C.plan("call_mute", {"what": "speaker", "to": "off"})


class Calls(Base):
    def test_no_call(self):
        self.w.add(5, "brave.exe", "YouTube - Brave", ["Mute (m)"], "youtube.com/watch?v=1")
        self.w.add(6, "ms-teams.exe", "Chat | Microsoft Teams", ["New chat", "Mute"])
        self.assertEqual(self.say("mute me"), C.NO_CALL)
        self.assertEqual(self.w.pressed, [])

    def test_mute_and_never_twice(self):
        self.teams()
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")
        self.assertEqual(self.say("mute me"), "You're already muted in Teams.")
        self.assertEqual(self.w.pressed, ["Mute mic (Ctrl+Shift+M)"])
        self.assertEqual(self.say("unmute me"), "You're unmuted in Teams.")
        self.assertEqual(self.say("unmute me"), "You're already unmuted in Teams.")
        self.assertEqual(len(self.w.pressed), 2)
        self.assertEqual((self.w.keys, self.w.front), ([], 99))

    def test_each_app(self):
        for add, name in ((self.teams, "Teams"), (self.meet, "Meet"), (self.zoom, "Zoom")):
            self.w.__init__()
            add()
            self.assertEqual(self.say("camera off"), f"Your camera is off in {name}.")
            self.assertEqual(self.say("camera off"), f"Your camera is already off in {name}.")
            self.assertEqual(self.say("mute me"), f"You're muted in {name}.")
            self.assertEqual(self.say("turn my camera on"), f"Your camera is on in {name}.")
            self.assertEqual(len(self.w.pressed), 3)

    def test_teams_on_the_web(self):
        self.w.add(4, "msedge.exe", "Meeting | Microsoft Teams - Microsoft Edge", TEAMS, TEAMS_WEB_URL)
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")

    def test_a_web_view_gets_a_second_look(self):
        self.teams()
        first, real = [True], self.w.buttons

        def slow(hwnd):
            return [] if first and first.pop() else real(hwnd)
        self.w.buttons = slow
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")

    def test_his_own_switch_of_window_stays(self):
        self.teams()

        def pressed(ref):
            ref.name, self.w.front = FLIPS[ref.name], 42
            return True
        self.w.press_button = pressed
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")
        self.assertEqual((self.w.raised, self.w.front), ([], 42))

    def test_no_button_no_press(self):
        for names in (["Leave (Ctrl+Shift+H)"], ["Microphone", "Leave"], ["Mute", "Unmute", "Leave"]):
            self.w.__init__()
            self.teams(names)
            self.assertEqual(self.say("mute me"), "I can't see your mic button in Teams, so I left it.", names)
            self.assertEqual((self.w.pressed, self.w.keys), ([], []))

    def test_other_peoples_buttons_are_left(self):
        self.zoom([Button("Mute", in_list=True), "Mute Rohan", "Mute All", "End"])
        self.assertEqual(self.say("mute me"), "I can't see your mic button in Zoom, so I left it.")
        self.assertEqual(self.w.pressed, [])

    def test_a_bare_name_needs_a_call(self):
        self.teams(["Mute"])                    # a voice note's player in a chat
        self.assertEqual(self.say("mute me"), C.NO_CALL)
        self.assertEqual(self.w.pressed, [])

    def test_a_video_called_meet_is_no_call(self):
        self.meet(["Mute (m)"], url="youtube.com/watch?v=1")
        self.assertEqual(self.say("mute me"), C.NO_CALL)
        self.assertEqual(self.w.pressed, [])

    def test_address_unreadable(self):
        self.meet(["Mute (m)"], url="")
        self.assertNotIn("muted", self.say("mute me"))
        self.assertEqual(self.w.pressed, [])
        self.w.__init__()
        self.meet(MEET, url="")                 # the installed app: "Leave call" proves the call
        self.assertEqual(self.say("mute me"), "You're muted in Meet.")

    def test_call_behind_another_tab_or_window(self):
        self.w.tabs = ["Inbox", "Meet - abc-defg-hij"]
        self.assertEqual(self.say("mute me"), "I can't see your mic button in Meet, so I left it.")
        self.w.__init__()
        self.w.app = "Zoom"
        self.assertEqual(self.say("camera off"), "I can't see your camera button in Zoom, so I left it.")
        self.w.__init__()
        self.w.app, self.w.tabs = "brave", ["Google Meet", "Microsoft Teams"]
        self.assertEqual(self.say("mute me"), "I can't see your mic button in Teams, so I left it.")
        self.w.app = ""
        self.assertEqual(self.say("mute me"), C.NO_CALL)

    def test_two_calls(self):
        self.teams()
        self.zoom()
        self.assertIn("Calls are open in Teams and Zoom", self.say("mute me"))
        self.assertEqual(self.w.pressed, [])
        self.assertEqual(self.say("mute me in Zoom"), "You're muted in Zoom.")
        self.assertEqual(self.say("mute me in Meet"), "No Meet call is open.")
        self.w.front = 1
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")

    def test_shortcut_only_when_the_press_fails(self):
        self.teams()
        self.w.invoke_works = False
        self.assertEqual(self.say("mute me"), "You're muted in Teams.")
        self.assertEqual(self.w.keys, ["ctrl+shift+m"])
        self.assertEqual((self.w.raised, self.w.front), ([1, 99], 99))     # and back to what was in front

    def test_no_shortcut_without_the_window_in_front(self):
        for change in ({"can_front": False}, {"game": True}):
            self.w.__init__()
            self.teams()
            self.w.invoke_works = False
            self.w.__dict__.update(change)
            self.assertEqual(self.say("mute me"), "I couldn't press the mic button in Teams, so I left it.")
            self.assertEqual(self.w.keys, [])
        self.w.__init__()                       # Teams on the web has no camera key
        self.w.add(4, "brave.exe", "Meeting | Microsoft Teams - Brave", TEAMS, TEAMS_WEB_URL)
        self.w.invoke_works = False
        self.assertEqual(self.say("camera off"), "I couldn't press the camera button in Teams, so I left it.")
        self.assertEqual((self.w.keys, self.w.raised), ([], []))

    def test_a_press_that_changed_nothing_is_said(self):
        self.teams()
        self.w.press_takes = False
        self.assertEqual(self.say("mute me"), "I pressed it, but Teams still shows your mic on. Check it.")
        self.assertEqual((len(self.w.pressed), self.w.keys), (1, []))      # never a second flip

    def test_unreadable_after_the_press(self):
        self.teams()

        def gone(ref):
            self.w.btns[1] = []
            return True
        self.w.press_button = gone
        self.assertEqual(self.say("mute me"), "I pressed it, but I can't see if your mic is off now. Check Teams.")

    def test_opening_needs_a_sure_voice(self):
        self.teams(["Unmute mic", "Leave"])
        C.enable(tools=SimpleNamespace(screen_allowed=False))
        self.assertEqual(self.say("unmute me"), C.AT_PC)
        self.assertEqual(self.w.pressed, [])

    def test_stopped(self):
        self.teams()
        C.enable(hooks=SimpleNamespace(cancelled=lambda: True))
        self.assertEqual(self.say("mute me"), "")
        self.assertEqual(self.w.pressed, [])


class Labels(unittest.TestCase):
    def test_names(self):
        for raw, want in (("Mute (Ctrl+Shift+M)", ("mic", True)), ("Unmute mic", ("mic", False)),
                          ("Turn on microphone (ctrl + d)", ("mic", False)), ("Mute my audio, Alt+A", ("mic", True)),
                          ("Unmute, currently muted, Alt+A", ("mic", False)), ("Turn camera on", ("camera", False)),
                          ("Turn off camera (ctrl + e)", ("camera", True)), ("Start my video, Alt+V", ("camera", False)),
                          ("Stop Video", ("camera", True))):
            self.assertEqual(C._read_button(raw)[:2], want, raw)
        for raw in ("Mute participant", "Mute all", "Mute tab", "Mute notifications", "Turn on captions",
                    "Start recording", "Microphone", "Camera"):
            self.assertIsNone(C._read_button(raw), raw)


if __name__ == "__main__":
    unittest.main()
