"""Jarvis starts at sign-in (design note: "This app should open by default in
startup."). Fake clock, fake mic / network / shortcut maker: never the real Startup
folder, mic or network."""
import unittest
from pathlib import Path
from unittest import mock

from jarvis import autostart, app

CFG = {"general": {"startup_delay_s": 10.0, "startup_mic_wait_s": 90.0,
                   "startup_net_wait_s": 45.0},
       "audio": {"device": "Lenovo FHD Webcam"}}


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.slept += s


def wait(cfg=CFG, mic=lambda: True, net=lambda: True, running=lambda: False):
    c = Clock()
    go, facts = autostart.wait_for_sign_in(cfg, mic=mic, net=net, running=running,
                                           sleep=c.sleep, clock=c)
    return go, facts, c


class WaitTest(unittest.TestCase):
    def test_everything_ready_starts_after_the_delay(self):
        go, facts, c = wait()
        self.assertTrue(go)
        self.assertEqual(c.slept, 10.0)
        self.assertTrue(facts["mic"] and facts["net"])

    def test_waits_for_the_mic_to_show_up(self):
        c0 = {"n": 0}

        def mic():
            c0["n"] += 1
            return c0["n"] >= 6                     # appears on the 6th look
        go, facts, c = wait(mic=mic)
        self.assertTrue(go)
        self.assertTrue(facts["mic"])
        self.assertAlmostEqual(c.slept, 10.0 + 5 * autostart.POLL_S)

    def test_no_mic_or_network_still_starts_after_the_limits(self):
        go, facts, c = wait(mic=lambda: False, net=lambda: False)
        self.assertTrue(go)
        self.assertFalse(facts["mic"])
        self.assertFalse(facts["net"])
        self.assertGreaterEqual(c.slept, 10.0 + 90.0)
        self.assertLess(c.slept, 10.0 + 90.0 + 2 * autostart.POLL_S)

    def test_only_the_network_missing_waits_its_own_limit(self):
        go, facts, c = wait(net=lambda: False)
        self.assertTrue(go)
        self.assertGreaterEqual(c.slept, 10.0 + 45.0)
        self.assertLess(c.slept, 10.0 + 90.0)

    def test_a_jarvis_started_meanwhile_wins(self):
        c0 = {"n": 0}

        def running():
            c0["n"] += 1
            return c0["n"] > 2
        go, _facts, c = wait(running=running)
        self.assertFalse(go)
        self.assertLess(c.slept, 10.0)

    def test_running_while_waiting_for_the_mic(self):
        state = {"up": False}

        def mic():
            state["up"] = True                      # he started Jarvis by hand meanwhile
            return False
        go, _facts, _c = wait(mic=mic, running=lambda: state["up"])
        self.assertFalse(go)

    def test_defaults_without_settings(self):
        go, facts, c = wait(cfg={"audio": {}})
        self.assertTrue(go)
        self.assertEqual(facts["delay_s"], autostart.DEFAULTS["startup_delay_s"])


class ShortcutTest(unittest.TestCase):
    def test_refuses_inside_the_app_package(self):
        with mock.patch.object(autostart, "_in_package", return_value="Claude_x"), \
                mock.patch.object(autostart, "_make_shortcut") as make:
            out = autostart.install()
        self.assertIn("Not done", out)
        make.assert_not_called()

    def test_shortcut_runs_pythonw_with_startup(self):
        lnk = Path("C:/nowhere/Startup/Jarvis.lnk")
        with mock.patch.object(autostart, "_in_package", return_value=None), \
                mock.patch.object(autostart, "shortcut_path", return_value=lnk), \
                mock.patch.object(Path, "mkdir"), \
                mock.patch.object(autostart, "_make_shortcut") as make:
            out = autostart.install()
        make.assert_called_once()
        target_lnk, target, args, workdir, _icon = make.call_args[0]
        self.assertEqual(target_lnk, lnk)
        self.assertEqual(target.name.lower(), "pythonw.exe")
        self.assertEqual(args, "-m jarvis --startup")
        self.assertEqual(workdir, autostart.ROOT)
        self.assertIn("sign in", out)

    def test_remove_refuses_inside_the_app_package(self):
        with mock.patch.object(autostart, "_in_package", return_value="Claude_x"), \
                mock.patch.object(autostart, "shortcut_path") as sp:
            out = autostart.remove()
        self.assertIn("Not done", out)
        sp.assert_not_called()


class MainTest(unittest.TestCase):
    def test_sign_in_start_leaves_quietly_when_jarvis_runs(self):
        with mock.patch.object(app, "_setup_logging"), \
                mock.patch.object(app, "_app_package", return_value=None), \
                mock.patch.object(app, "load_config", return_value=CFG), \
                mock.patch.object(autostart, "wait_for_sign_in",
                                  return_value=(False, {})), \
                mock.patch.object(app, "_single_instance") as single, \
                mock.patch.object(app, "_notice") as notice:
            with self.assertRaises(SystemExit) as cm:
                app.main(["--startup"])
        self.assertEqual(cm.exception.code, 0)
        single.assert_not_called()
        notice.assert_not_called()

    def test_default_has_no_fixed_wait(self):
        # 2026-11-24 ("it takes a lot of time to load when pc boots"): mic and network
        # ready -> start at once.
        go, facts, c = wait(cfg={"general": {}, "audio": {"device": "Lenovo"}})
        self.assertTrue(go)
        self.assertEqual(c.slept, 0.0)
        self.assertEqual(facts["delay_s"], 0.0)

    def test_task_install_asks_for_a_normal_priority_task_with_no_time_limit(self):
        ran = []

        def fake_ps(script, **env):
            ran.append((script, env))
            return mock.Mock(returncode=0, stdout="ok\n", stderr="")
        with mock.patch.object(autostart, "_ps", side_effect=fake_ps):
            out = autostart.install_task()
        self.assertIn("as soon as you sign in", out)
        script, env = ran[0]
        self.assertIn("-AtLogOn", script)
        self.assertIn("-Priority 4", script)
        self.assertIn("[TimeSpan]::Zero", script)
        self.assertIn("IgnoreNew", script)
        self.assertEqual(env["JV_ARGS"], "-m jarvis --startup")
        self.assertTrue(env["JV_TARGET"].endswith("pythonw.exe"))

    def test_task_install_failure_says_so(self):
        with mock.patch.object(autostart, "_ps", return_value=mock.Mock(
                returncode=1, stdout="", stderr="Access is denied.")):
            self.assertIn("Not done: Access is denied.", autostart.install_task())

    def test_plain_start_doesnt_wait(self):
        with mock.patch.object(app, "_setup_logging"), \
                mock.patch.object(app, "_app_package", return_value=None), \
                mock.patch.object(app, "load_config", return_value=CFG), \
                mock.patch.object(autostart, "wait_for_sign_in") as waited, \
                mock.patch.object(app, "_single_instance", return_value=False), \
                mock.patch.object(app, "_notice"):
            with self.assertRaises(SystemExit):
                app.main([])
        waited.assert_not_called()


if __name__ == "__main__":
    unittest.main()
