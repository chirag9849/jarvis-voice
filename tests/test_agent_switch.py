"""A Telegram screen task may move to another app (design note: "No, I think it's
fine if it switches apps through the Telegram thing"). Fakes only: a fake desktop with
several windows, a fake Claude, no real windows, mouse, keys or credit."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import agent, eyes, tools

from test_agent import Base, FakeDesktop, block, click, text

HOME, WA, BANK, PM, TERM, MAIL, SPOT = 4242, 5001, 5002, 5003, 5004, 5005, 7000


def switch(app, i=1):
    """A switch_app call as Claude sends it (a plain tool, no toolset)."""
    return block("tool_use", id=f"s{i}", name=agent.SWITCH_TOOL, input={"app": app})


class Windows(FakeDesktop):
    """Several windows: hwnd -> (exe, title, url); find() by name."""

    def __init__(self):
        super().__init__()
        self.wins = {
            HOME: ("brave.exe", "Stranger Things - Netflix - Brave", "netflix.com/watch/1"),
            WA: ("whatsapp.exe", "WhatsApp", ""),
            BANK: ("brave.exe", "HDFC NetBanking - Brave", "netbanking.hdfcbank.com/login"),
            PM: ("bitwarden.exe", "Vault", ""),
            TERM: ("windowsterminal.exe", "Terminal", ""),
            MAIL: ("brave.exe", "Inbox - Gmail - Brave", "mail.google.com/mail/u/0"),
            SPOT: ("spotify.exe", "Spotify", ""),
        }
        self.found = {"WhatsApp": WA, "Statements": BANK, "Vault": PM, "Tabs": TERM,
                      "Mail": MAIL, "Spotify": SPOT}

    def title(self, hwnd):
        return self.wins.get(hwnd, ("", "", ""))[1]

    def exe(self, hwnd):
        return self.wins.get(hwnd, ("", "", ""))[0]

    def url(self, hwnd):
        return self.wins.get(hwnd, ("", "", ""))[2]


class SwitchBase(Base):
    def setUp(self):
        p = mock.patch.object(agent, "_gaming", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def go(self, script, n=3, goal="send hi to Rohan on WhatsApp", d=None, **kw):
        d = d or Windows()
        with self.assertLogs("jarvis", level="INFO") as logs:
            res = self.task(script, n, goal, d, **kw)
        self.logs = "\n".join(logs.output)
        return res, d

    def task(self, script, n, goal, d, opener=None, cancel=None):
        from test_agent import FakeClient
        client = FakeClient(script)
        self.client = client
        t = agent.ScreenTask(goal, None, lambda s, x=None: None, cancel, client=client,
                             cfg={"settle_s": 0, "sonnet_retry": False}, desktop=d,
                             sleep=lambda s: None, switch_apps=n, opener=opener)
        self.t = t
        return t.run()

    def result_of(self, turn, tool_id):
        """The tool_result Claude got back for that call, in the request after `turn`."""
        msgs = self.client.sent[turn]["messages"]
        for m in msgs:
            if m["role"] == "user":
                for c in m["content"]:
                    if isinstance(c, dict) and c.get("tool_use_id") == tool_id:
                        found = c
        return found


class AllowedSwitch(SwitchBase):
    def test_switch_to_an_open_app_then_work_there(self):
        res, d = self.go({agent.HAIKU: [[text("Going to Spotify"), switch("Spotify")],
                                        [text("Clicking"), click(100, 100)],
                                        [text("DONE: Playing.")]]},
                         goal="play my liked songs on Spotify")
        self.assertTrue(res.done)
        self.assertEqual(d.brought, [SPOT])
        self.assertEqual(self.t.hwnd, SPOT)
        self.assertEqual(self.t.switches, 1)
        self.assertEqual(len(d.clicks), 1)          # the click landed after the switch
        r = self.result_of(1, "s1")
        self.assertFalse(r.get("is_error"))
        self.assertNotIn("toolset_name", r)          # a plain tool's result

    def test_log_line_names_the_program_not_the_page(self):
        self.go({agent.HAIKU: [[text("Going"), switch("WhatsApp")], [text("DONE: ok")]]})
        line = [x for x in self.logs.splitlines() if "switched apps" in x]
        self.assertEqual(len(line), 1)
        self.assertIn("(1 of 3): whatsapp.exe", line[0])
        self.assertNotIn("WhatsApp", line[0].split("whatsapp.exe")[0].split("): ")[-1])
        self.assertNotIn("Stranger Things", line[0])

    def test_the_tool_and_the_note_only_with_switches(self):
        self.go({agent.HAIKU: [[text("DONE: ok")]]})
        req = self.client.sent[0]
        self.assertEqual(req["tools"][0]["name"], agent.SWITCH_TOOL)
        self.assertIn("may move to another app", req["messages"][0]["content"][0]["text"])

    def test_opens_an_app_the_goal_names(self):
        d = Windows()
        d.found.pop("WhatsApp")
        opened = []

        def opener(name):
            opened.append(name)
            d.found["WhatsApp"] = WA
        res, d = self.go({agent.HAIKU: [[text("Opening"), switch("WhatsApp")],
                                        [text("DONE: ok")]]}, d=d, opener=opener)
        self.assertEqual(opened, ["WhatsApp"])
        self.assertEqual(self.t.hwnd, WA)
        self.assertIn("opened it", self.logs)

    def test_never_opens_an_app_the_goal_does_not_name(self):
        d = Windows()
        d.found.pop("WhatsApp")
        opener = mock.Mock()
        self.go({agent.HAIKU: [[text("Opening"), switch("WhatsApp")], [text("CANT: no")]]},
                goal="turn on English subtitles", d=d, opener=opener)
        opener.assert_not_called()
        r = self.result_of(1, "s1")
        self.assertTrue(r["is_error"])
        self.assertIn("opens an app only when the task names it", r["content"])


class NeverSwitch(SwitchBase):
    def refused(self, app, words):
        res, d = self.go({agent.HAIKU: [[text("Going"), switch(app)], [text("CANT: no")]]})
        r = self.result_of(1, "s1")
        self.assertTrue(r["is_error"])
        self.assertIn(words, r["content"])
        self.assertEqual(d.brought, [])
        self.assertEqual(self.t.hwnd, HOME)
        self.assertEqual(self.t.switches, 0)

    def test_bank_by_name(self):
        self.refused("HDFC Bank", "bank, payment or trading app")

    def test_payment_app_by_name(self):
        self.refused("Google Pay", "bank, payment or trading app")

    def test_bank_page_by_its_address(self):
        self.refused("Statements", "won't switch there")

    def test_password_manager_by_name(self):
        self.refused("Bitwarden", "password manager")

    def test_password_manager_by_its_program(self):
        self.refused("Vault", "won't switch there")

    def test_system_tool_by_name(self):
        self.refused("PowerShell", "system tool")
        self.refused("Windows Update", "system tool")

    def test_system_tool_by_its_program(self):
        self.refused("Tabs", "won't switch there")

    def test_a_game_running(self):
        with mock.patch.object(agent, "_gaming", return_value=True):
            self.refused("WhatsApp", "A game is running")

    def test_settings_security_page_is_never_worked_in(self):
        d = Windows()
        d.wins[6000] = ("systemsettings.exe", "Settings", "")
        d.found["Settings"] = 6000
        d.section = "Privacy & security"
        res, d = self.go({agent.HAIKU: [[text("Going"), switch("Settings")],
                                        [text("Clicking"), click(100, 100)],
                                        [text("CANT: no")]]}, goal="turn on dark mode",
                         d=d)
        self.assertEqual(d.clicks, [])               # the page checks still hold there


class Bounds(SwitchBase):
    def test_at_most_the_limit(self):
        d = Windows()
        d.wins[7000] = ("spotify.exe", "Spotify", "")
        d.found["Spotify"] = 7000
        res, d = self.go({agent.HAIKU: [[text("a"), switch("WhatsApp", 1)],
                                        [text("b"), switch("Spotify", 2)],
                                        [text("c"), switch("WhatsApp", 3)],
                                        [text("CANT: no")]]}, n=2, d=d)
        self.assertEqual(self.t.switches, 2)
        self.assertEqual(d.brought, [WA, 7000])
        r = self.result_of(3, "s3")
        self.assertTrue(r["is_error"])
        self.assertIn("at most 2 time(s)", r["content"])

    def test_no_switches_no_tool_and_refused(self):
        res, d = self.go({agent.HAIKU: [[text("a"), switch("WhatsApp")],
                                        [text("CANT: no")]]}, n=0)
        self.assertNotIn(agent.SWITCH_TOOL, [t.get("name") for t in self.client.sent[0]["tools"]])
        self.assertNotIn("may move to another app",
                         self.client.sent[0]["messages"][0]["content"][0]["text"])
        self.assertEqual(d.brought, [])
        self.assertIn("isn't allowed", self.result_of(1, "s1")["content"])

    def test_stop_word_during_a_switch(self):
        d = Windows()
        fired = {"on": False}

        class Cancel:
            def is_set(self):
                return fired["on"]

            def __call__(self):
                return fired["on"]
        real = d.bring_up

        def slow_bring(hwnd):
            fired["on"] = True                       # "terminate" while switching
            d.brought.append(hwnd)                   # Windows hasn't switched yet
            return True
        d.bring_up = slow_bring
        res, d = self.go({agent.HAIKU: [[text("a"), switch("WhatsApp")],
                                        [text("DONE: ok")]]}, d=d, cancel=Cancel())
        self.assertFalse(res.done)
        self.assertEqual(self.t.switches, 0)
        self.assertEqual(self.t.hwnd, HOME)
        self.assertNotIn("switched apps", self.logs)
        self.assertIsNotNone(real)

    def test_home_only_grants_stay_in_the_first_window(self):
        d = Windows()
        t = agent.ScreenTask("delete the old chat", None, lambda s, x=None: None, None,
                             client=object(), cfg={}, desktop=d, sleep=lambda s: None,
                             grants=[{"kind": "delete"}, {"kind": "any"}], switch_apps=3)
        t.hwnd = t._home = HOME
        self.assertTrue(t._has("delete"))
        t.hwnd = WA                                  # after a switch
        self.assertFalse(t._has("delete"))
        self.assertTrue(t._has("any"))               # the easier tier goes along


class ToolsWiring(unittest.TestCase):
    """tools gives a screen task switches only for a Telegram command with full access."""

    def make(self, remote, agent_cfg=None):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"agent": dict(agent_cfg or {}), "general": {"browser": "x"}}
        t.memory = mock.Mock()
        t.cancel = SimpleNamespace(is_set=lambda: False, wait=lambda s=None: False)
        t.heard = None
        t.screen_allowed = True
        t.remote = remote
        return t

    def run_screen(self, t, goal="turn on English subtitles"):
        made = {}

        class FakeTask:
            def __init__(self, goal, window=None, progress=None, cancel=None, **kw):
                made.update(kw)
                self.grants = agent._grants(kw.get("grants"))
                self.switched = ["whatsapp.exe"] if kw.get("switch_apps") else []

            def run(self):
                return agent.TaskResult(True, "Done.", 0.0, 1, [])
        with mock.patch.object(agent, "ScreenTask", FakeTask), \
                mock.patch.object(eyes, "_eyes", mock.Mock()):
            t._run_screen(goal)
        return made

    def test_voice_never_switches(self):
        made = self.run_screen(self.make(False))
        self.assertEqual(made["switch_apps"], 0)
        self.assertIsNone(made["opener"])

    def test_telegram_full_access_gets_the_default_limit(self):
        t = self.make(True)
        made = self.run_screen(t)
        self.assertEqual(made["switch_apps"], 3)
        self.assertIsNotNone(made["opener"])
        self.assertEqual(t.agent_report["switched"], ["whatsapp.exe"])

    def test_setting_turns_it_off(self):
        made = self.run_screen(self.make(True, {"remote_switch_apps": False}))
        self.assertEqual(made["switch_apps"], 0)

    def test_limit_setting(self):
        made = self.run_screen(self.make(True, {"remote_max_switches": 1}))
        self.assertEqual(made["switch_apps"], 1)

    def test_defaults(self):
        from jarvis.config import DEFAULTS
        self.assertIs(DEFAULTS["agent"]["remote_switch_apps"], True)
        self.assertEqual(DEFAULTS["agent"]["remote_max_switches"], 3)

    def test_opener_refuses_never_apps(self):
        t = self.make(True)
        for name in ("SBI Bank", "1Password", "Command Prompt"):
            with self.assertRaises(tools.ToolError):
                t._switch_open(name)

    def test_opener_refuses_a_found_app_that_is_a_system_tool(self):
        t = self.make(True)
        with mock.patch.object(tools, "web_app", return_value=None), \
                mock.patch.object(tools.Tools, "find_app",
                                  return_value={"Name": "Thing",
                                                "AppID": "C:\\Windows\\regedit.exe"}), \
                mock.patch.object(tools.Tools, "_launch_app") as launch:
            with self.assertRaises(tools.ToolError):
                t._switch_open("Thing")
            launch.assert_not_called()

    def test_opener_launches_an_ordinary_app(self):
        t = self.make(True)
        app = {"Name": "Excel", "AppID": "D:\\Apps\\Office\\excel.exe"}
        with mock.patch.object(tools, "web_app", return_value=None), \
                mock.patch.object(tools.Tools, "find_app", return_value=app), \
                mock.patch.object(tools.Tools, "_launch_app") as launch:
            t._switch_open("Excel")
        launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
