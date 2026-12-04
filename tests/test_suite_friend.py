"""Friend mode: PIN activation, the hourly check as the kill switch, and signed updates. No network, fake service."""
import base64
import hashlib
import io
import json
import unittest
import zipfile
from pathlib import Path

from suite import cli, signing, status, updates
from suite.context import make_ctx
from suite.friend import ActivationError
from suite.layout import ModeError
from suite.world import HttpReply

from tests.suite_fakes import (FakeService, FakeWorld, friend_files, have_crypto, make_key, sign, temp_root,
                               write_part)


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class FriendBase(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        self.key, self.public, self.key_b64 = make_key()
        friend_files(self.root / "suite", self.public)
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"})
        self.world = FakeWorld()
        self.service = FakeService(self.world, self.key)
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.access = self.ctx.access

    def tearDown(self):
        self.tmp.cleanup()

    def activate(self):
        self.access.activate("abcd-2345")


class ActivationTests(FriendBase):
    def test_mode_is_friend_and_not_activated_blocks(self):
        self.assertEqual(self.ctx.mode, "friend")
        self.assertEqual(self.access.status(), "not_activated")
        self.assertIn("8 characters", self.access.block_message())

    def test_activation_with_the_right_pin(self):
        self.activate()
        self.assertEqual(self.access.status(), "ok")
        self.assertIsNone(self.access.block_message())
        sent = json.loads(self.world.requests[0]["body"])
        self.assertEqual(set(sent), {"pin", "pc", "platform"})
        self.assertNotIn("machine-one", self.world.requests[0]["body"].decode())    # only a hash leaves the PC
        self.assertTrue(self.world.requests[0]["url"].endswith("/activate"))

    def test_wrong_pin_and_bad_shape(self):
        with self.assertRaises(ActivationError) as cm:
            self.access.activate("WXYZ-6789")
        self.assertIn("not right", str(cm.exception))
        with self.assertRaises(ActivationError):
            self.access.activate("12")
        self.assertEqual(len(self.world.requests), 1)       # the short one never left the PC

    def test_answer_signed_by_another_key_is_refused(self):
        other, _, _ = make_key()
        self.service.key = other
        with self.assertRaises(ActivationError):
            self.activate()
        self.assertEqual(self.access.status(), "not_activated")

    def test_activation_is_for_this_pc_only(self):
        self.activate()
        self.world.machine = "another-machine"
        self.assertEqual(self.access.status(), "not_activated")

    def test_offline_activation_says_so(self):
        self.world.http_handler = FakeWorld().http_handler
        with self.assertRaises(ActivationError) as cm:
            self.activate()
        self.assertIn("internet", str(cm.exception))


class CheckTests(FriendBase):
    def test_lease_runs_out_after_three_days_and_a_check_renews(self):
        self.activate()
        self.world.clock += 2 * 86400
        self.assertEqual(self.access.status(), "ok")
        self.world.clock += 2 * 86400
        self.assertEqual(self.access.status(), "lapsed")
        self.assertTrue(self.access.run_check())
        self.assertEqual(self.access.status(), "ok")

    def test_cancelled_blocks_and_stays_until_a_new_pin(self):
        self.activate()
        self.service.state = "cancelled"
        self.access.run_check()
        self.assertEqual(self.access.status(), "cancelled")
        self.service.state = "active"
        self.assertFalse(self.access.run_check())
        self.assertEqual(self.access.status(), "cancelled")
        self.activate()
        self.assertEqual(self.access.status(), "ok")

    def test_check_with_no_internet_neither_renews_nor_blocks(self):
        self.activate()
        self.world.http_handler = FakeWorld().http_handler
        self.assertFalse(self.access.run_check())
        self.assertEqual(self.access.status(), "ok")

    def test_a_replayed_or_forged_check_is_ignored(self):
        self.activate()

        def handler(method, url, body, headers):
            data = json.loads(body)
            msg = sign(self.key, {"v": 1, "kind": "suite-check", "invite": data["invite"], "pc": data["pc"],
                                  "nonce": "not-the-nonce", "state": "cancelled", "at": "2027-01-01T00:00:00Z"})
            return HttpReply(200, json.dumps(msg).encode())
        self.world.http_handler = handler
        self.assertFalse(self.access.run_check())
        self.assertEqual(self.access.status(), "ok")

    def test_relay_kind_never_passes(self):
        body = {"v": 1, "kind": "check", "invite": "x", "pc": "y", "state": "active"}
        message = sign(self.key, body)
        self.assertIsNone(signing.signed_body(self.access.policy, message))

    def test_cli_check_stops_every_running_part_when_cancelled(self):
        self.activate()
        self.world.mutexes.add("Local\\J")
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())
        self.service.state = "cancelled"
        out = io.StringIO()
        import contextlib
        stopped = []
        orig = status.stop_all
        status.stop_all = lambda ctx, say=print: stopped.append(True)
        try:
            with contextlib.redirect_stdout(out):
                cli.main(["--root", str(self.root), "check", "--quiet"], world=self.world, suite_dir=self.root / "suite")
        finally:
            status.stop_all = orig
        self.assertTrue(stopped)
        self.assertEqual(out.getvalue(), "")

    def installed(self):
        """jarvis installed to start at sign-in, with its venv's pythonw there; starting it shows its mutex."""
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"}, at_sign_in=True)
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        exe = self.ctx.layout.venv_python("jarvis", "windows", windowless=True)
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())
        self.world.on_spawn = lambda world, argv: world.mutexes.add("Local\\J")

    def cli(self, *args):
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), *args], world=self.world, suite_dir=self.root / "suite")
        return code, out.getvalue()

    def test_sign_in_start_after_days_offline_asks_once_and_starts(self):
        # The friend sign-in task runs "suite start <id>". A PC that was offline for 3+ days is lapsed: start asks
        # the service once and starts the part when access is confirmed, instead of refusing until the next check.
        self.activate()
        self.installed()
        self.world.clock += 4 * 86400
        self.assertEqual(self.access.status(), "lapsed")
        code, out = self.cli("start", "jarvis")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.world.spawned), 1)
        self.assertTrue(self.world.requests[-1]["url"].endswith("/check"))

    def test_too_early_for_the_network_then_the_check_starts_the_parts(self):
        self.activate()
        self.installed()
        self.world.clock += 4 * 86400
        answer = self.world.http_handler
        self.world.http_handler = FakeWorld().http_handler          # no network yet at sign-in
        code, out = self.cli("start", "jarvis")
        self.assertEqual((code, self.world.spawned), (1, []))
        self.assertIn("could not confirm", out)
        self.world.http_handler = answer                              # two minutes later, the check task
        code, _ = self.cli("check", "--quiet")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.world.spawned), 1)
        self.assertIn("Local\\J", self.world.mutexes)

    def test_a_cancelled_pc_stays_off_at_sign_in(self):
        self.activate()
        self.installed()
        self.service.state = "cancelled"
        self.cli("check", "--quiet")
        self.assertEqual(self.access.status(), "cancelled")
        code, out = self.cli("start", "jarvis")
        self.assertEqual((code, self.world.spawned), (1, []))
        self.assertIn("cancelled", out)

    def test_parts_refuse_to_start_when_not_ok(self):
        self.ctx.state.record_install("windows", ["jarvis"], "py", self.world.now())
        ok, words = status.start_part(self.ctx, self.ctx.part("jarvis"))
        self.assertFalse(ok)
        self.assertIn("PIN", words)


class ModeErrorTests(unittest.TestCase):
    def test_half_copied_pack_refuses_to_run(self):
        with temp_root() as tmp:
            (Path(tmp) / "suite").mkdir()
            (Path(tmp) / "suite" / "invite.json").write_text('{"url": "https://x.example/"}', encoding="utf-8")
            with self.assertRaises(ModeError):
                make_ctx(tmp, FakeWorld(), Path(tmp) / "suite")
            out = io.StringIO()
            import contextlib
            with contextlib.redirect_stdout(out):
                code = cli.main(["--root", tmp, "parts"], world=FakeWorld(), suite_dir=Path(tmp) / "suite")
            self.assertEqual(code, 2)


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


@unittest.skipUnless(have_crypto(), "needs the cryptography package to make test keys")
class UpdateTests(FriendBase):
    def pack(self, version="20300101.000000", **over):
        files = {"SuitePack/suite/Install-Suite.ps1": "x", "SuitePack/suite/__main__.py": "x",
                 "SuitePack/suite/activation_public.json": "{}", "SuitePack/suite/invite.json": "{}",
                 "SuitePack/pack_version.json": json.dumps({"version": version, "label": "1.1",
                                                            "platform": "windows"})}
        files.update(over)
        return make_zip(files)

    def reply(self, packed, kind="suite-pack", platform="windows", sha=None, notes="Fixes."):
        body = {"v": 1, "kind": kind, "version": "20300101.000000", "label": "1.1", "platform": platform,
                "sha256": sha or hashlib.sha256(packed).hexdigest(), "notes": notes}
        return {"manifest": sign(self.key, body), "pack": base64.b64encode(packed).decode()}

    def test_good_update_installs_and_reports(self):
        self.activate()
        packed = self.pack()
        said, ran = [], []
        code = updates.run_friend_update(self.ctx.layout, self.world, self.access, say=said.append,
                                         fetcher=lambda a, t, p: self.reply(packed),
                                         installer=lambda w, pack, target: ran.append((pack, target)) or 0)
        self.assertEqual(code, 0)
        self.assertEqual(len(ran), 1)
        self.assertTrue(any("1.1" in s for s in said))

    def test_refused_cases_install_nothing(self):
        self.activate()
        packed = self.pack()
        cases = {
            "relay kind": self.reply(packed, kind="pack"),
            "wrong platform": self.reply(packed, platform="mac"),
            "wrong checksum": self.reply(packed, sha="0" * 64),
            "unsigned": {"manifest": {"payload": "{}", "sig": "AAAA"}, "pack": ""},
        }
        for name, reply in cases.items():
            ran = []
            code = updates.run_friend_update(self.ctx.layout, self.world, self.access, say=lambda *_: None,
                                             fetcher=lambda a, t, p, r=reply: r,
                                             installer=lambda *a: ran.append(1) or 0)
            self.assertEqual(code, 1, name)
            self.assertEqual(ran, [], name)

    def test_pack_missing_its_installer_is_refused(self):
        self.activate()
        packed = self.pack(**{"SuitePack/suite/Install-Suite.ps1": "x"})
        zf = zipfile.ZipFile(io.BytesIO(packed))
        files = {n: zf.read(n) for n in zf.namelist() if not n.endswith("invite.json")}
        packed = make_zip({k: v.decode() if isinstance(v, bytes) else v for k, v in files.items()})
        ran = []
        code = updates.run_friend_update(self.ctx.layout, self.world, self.access, say=lambda *_: None,
                                         fetcher=lambda a, t, p: self.reply(packed),
                                         installer=lambda *a: ran.append(1) or 0)
        self.assertEqual(code, 1)
        self.assertEqual(ran, [])

    def test_blocked_access_cannot_update(self):
        said = []
        code = updates.run_friend_update(self.ctx.layout, self.world, self.access, say=said.append,
                                         fetcher=lambda *a: self.fail("asked"), installer=lambda *a: 0)
        self.assertEqual(code, 1)
        self.assertTrue(said)

    def test_the_request_names_the_platform(self):
        self.activate()
        self.world.http_handler = lambda m, u, b, h: HttpReply(500, b"{}")
        with self.assertRaises(updates.UpdateError):
            updates.fetch(self.access, self.access.token(), "windows")
        sent = json.loads(self.world.requests[-1]["body"])
        self.assertEqual(sent["platform"], "windows")
        self.assertEqual(set(sent), {"invite", "pc", "platform"})
        self.assertTrue(self.world.requests[-1]["url"].endswith("/update"))

    def test_unzip_refuses_path_tricks(self):
        with temp_root() as tmp:
            for name in ("../evil.txt", "/abs.txt", "SuitePack/../../x"):
                with self.assertRaises(updates.UpdateError):
                    updates.unzip(make_zip({name: "x"}), Path(tmp))


if __name__ == "__main__":
    unittest.main()
